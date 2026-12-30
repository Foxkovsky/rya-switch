//! One abstract Unix socket per user and profile. No stale socket files after a crash.
mod diagnostics;

use std::hash::{DefaultHasher, Hash, Hasher};
use std::io::{self, Read, Write};
use std::os::fd::{AsRawFd, FromRawFd};
use std::os::linux::net::SocketAddrExt;
use std::os::unix::net::{SocketAddr, UnixListener, UnixStream};
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

fn address() -> io::Result<SocketAddr> {
    let mut h = DefaultHasher::new();
    crate::config::storage_dir()
        .map_err(io::Error::other)?
        .hash(&mut h);
    let name = format!(
        "layout-switcher-{}-{:x}",
        unsafe { libc::geteuid() },
        h.finish()
    );
    SocketAddr::from_abstract_name(name.as_bytes())
}

fn check(stream: &UnixStream) -> io::Result<()> {
    let mut cred: libc::ucred = unsafe { std::mem::zeroed() };
    let mut n = size_of::<libc::ucred>() as libc::socklen_t;
    // The kernel supplies credentials for the connected peer on both ends.
    let ok = unsafe {
        libc::getsockopt(
            stream.as_raw_fd(),
            libc::SOL_SOCKET,
            libc::SO_PEERCRED,
            (&raw mut cred).cast(),
            &mut n,
        ) == 0
            && n as usize == size_of::<libc::ucred>()
            && cred.uid == libc::geteuid()
    };
    if !ok {
        return Err(io::ErrorKind::PermissionDenied.into());
    }
    stream.set_nonblocking(true)
}

pub fn listen() -> io::Result<UnixListener> {
    let l = UnixListener::bind_addr(&address()?)?;
    l.set_nonblocking(true)?;
    Ok(l)
}

// A blocking connect can stall the editor before any read/write timeout
// applies. Linux AF_UNIX returns EAGAIN immediately on a full accept queue.
fn connect(addr: &SocketAddr) -> io::Result<UnixStream> {
    let name = addr.as_abstract_name().ok_or(io::ErrorKind::InvalidInput)?;
    // SAFETY: zero is a valid initial value for sockaddr_un, including the
    // leading NUL which distinguishes an abstract name from a file path.
    let mut raw: libc::sockaddr_un = unsafe { std::mem::zeroed() };
    raw.sun_family = libc::AF_UNIX as _;
    if name.len() >= raw.sun_path.len() {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    for (dst, &byte) in raw.sun_path[1..].iter_mut().zip(name) {
        *dst = byte as _;
    }
    let len = std::mem::offset_of!(libc::sockaddr_un, sun_path) + 1 + name.len();
    let flags = libc::SOCK_STREAM | libc::SOCK_CLOEXEC | libc::SOCK_NONBLOCK;
    let fd = unsafe { libc::socket(libc::AF_UNIX, flags, 0) };
    if fd < 0 {
        return Err(io::Error::last_os_error());
    }
    // SAFETY: transfer ownership immediately so every error closes fd.
    let stream = unsafe { UnixStream::from_raw_fd(fd) };
    // SAFETY: raw covers len initialized bytes and lives through connect.
    if unsafe { libc::connect(fd, (&raw const raw).cast(), len as _) } != 0 {
        return Err(io::Error::last_os_error());
    }
    check(&stream)?;
    Ok(stream)
}

// One extra byte detects oversize frames. EOF terminates a command or reply.
// A single deadline covers the entire frame, even when bytes arrive slowly.
fn read_frame<const N: usize>(mut stream: &UnixStream, deadline: Instant) -> io::Result<String> {
    let mut buf = [0u8; N];
    let mut used = 0;
    loop {
        let left = deadline
            .checked_duration_since(Instant::now())
            .ok_or(io::ErrorKind::TimedOut)?;
        match stream.read(&mut buf[used..]) {
            Ok(0) if used == 0 => return Err(io::ErrorKind::UnexpectedEof.into()),
            Ok(0) => {
                return String::from_utf8(buf[..used].to_vec())
                    .map_err(|_| io::ErrorKind::InvalidData.into());
            }
            Ok(n) => {
                used += n;
                if used == N {
                    return Err(io::ErrorKind::InvalidData.into());
                }
            }
            Err(e) if e.kind() == io::ErrorKind::Interrupted => continue,
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                let mut p = libc::pollfd {
                    fd: stream.as_raw_fd(),
                    events: libc::POLLIN,
                    revents: 0,
                };
                let ms = left.as_nanos().div_ceil(1_000_000) as i32;
                // SAFETY: one live fd and one writable pollfd for the call.
                let ready = unsafe { libc::poll(&raw mut p, 1, ms) };
                if ready == 0 {
                    return Err(io::ErrorKind::TimedOut.into());
                }
                if ready < 0 {
                    let err = io::Error::last_os_error();
                    if err.kind() != io::ErrorKind::Interrupted {
                        return Err(err);
                    }
                }
            }
            Err(e) => return Err(e),
        }
    }
}

pub fn receive(listener: &UnixListener) -> Option<(String, UnixStream)> {
    let (client, _) = listener.accept().ok()?;
    check(&client).ok()?;
    let body = read_frame::<8193>(&client, Instant::now() + Duration::from_millis(8)).ok()?;
    Some((body, client))
}

// Event delivery is best-effort. Never wait for the UI, even if its queue is full.
pub fn event(kind: &str) {
    if kind.len() <= 8192 - "event ".len()
        && let Ok(mut stream) = address().and_then(|addr| connect(&addr))
    {
        let _ = stream.write_all(format!("event {kind}").as_bytes());
    }
}

pub fn send(cmd: &str) -> io::Result<String> {
    if cmd.len() > 8192 {
        return Err(io::ErrorKind::InvalidInput.into());
    }
    let budget = if matches!(
        cmd,
        "enabled" | "bridge-state" | "system-state" | "toggle-pause"
    ) || cmd.starts_with("layout ")
        || cmd.starts_with("history-memory ")
        || cmd.starts_with("shared-layout ")
        || cmd.starts_with("find ")
    {
        Duration::from_millis(90)
    } else {
        Duration::from_secs(2)
    };
    let deadline = Instant::now() + budget;
    let mut socket = connect(&address()?)?;
    // Nonblocking writes fail immediately under backpressure.
    socket.write_all(cmd.as_bytes())?;
    socket.shutdown(std::net::Shutdown::Write)?;
    read_frame::<4097>(&socket, deadline)
}

fn session() -> bool {
    ["DISPLAY", "WAYLAND_DISPLAY"]
        .iter()
        .any(|k| std::env::var_os(k).is_some_and(|s| !s.is_empty()))
}
fn open_display() -> bool {
    session()
        && unsafe { crate::gtk::gtk_init_check(std::ptr::null_mut(), std::ptr::null_mut()) != 0 }
}

pub fn doctor() -> Result<String, String> {
    crate::config::Config::load()?;
    let (display, details) = if !session() {
        ("нет графической сессии", None)
    } else if !open_display() {
        ("дисплей недоступен", None)
    } else {
        ("дисплей доступен", Some(diagnostics::describe()))
    };
    let status = send("status").unwrap_or_else(|e| {
        if e.kind() == io::ErrorKind::ConnectionRefused {
            "Остановлен".into()
        } else {
            "Нет ответа".into()
        }
    });
    let mut report = format!("Профиль исправен · {display}\n{status}");
    if let Some(details) = details {
        report.push('\n');
        report.push_str(&details);
    }
    Ok(report)
}

pub fn headless() -> Result<(), String> {
    let listener = listen().map_err(|e| e.to_string())?;
    crate::records::init_history_memory();
    crate::config::Config::load()?;
    if !open_display() {
        return Err("Нет доступного дисплея X11 или Wayland".into());
    }
    let mut input = crate::system_input::SystemInput::default();
    let mut refresh = Instant::now();
    let mut paused = false;
    let mut epoch = 0u64;
    let mut poll = libc::pollfd {
        fd: listener.as_raw_fd(),
        events: libc::POLLIN,
        revents: 0,
    };
    loop {
        if Instant::now() >= refresh {
            let enabled =
                crate::config::Config::load().is_ok_and(|cfg| cfg.enabled("system-input"));
            input.update(enabled);
            refresh = Instant::now() + Duration::from_millis(300);
        }
        // No widgets, tray, notifications or GTK main loop. Drain display events
        // periodically and wake immediately for a request from an editor.
        for _ in 0..16 {
            if unsafe { crate::gtk::gtk_events_pending() } == 0 {
                break;
            }
            unsafe {
                crate::gtk::gtk_main_iteration_do(0);
            }
        }
        if unsafe { libc::poll(&raw mut poll, 1, 100) } < 0 {
            let err = io::Error::last_os_error();
            if err.kind() != io::ErrorKind::Interrupted {
                return Err(err.to_string());
            }
        }
        let Some((cmd, mut client)) = receive(&listener) else {
            continue;
        };
        let reply = match cmd.as_str() {
            _ if cmd.starts_with("history-memory ") => crate::records::history_memory(&cmd, paused),
            "system-state" => crate::system_input::state(paused, epoch),
            "bridge-state" => crate::bridge::state(paused, epoch),
            "enabled" => enabled(paused, epoch),
            _ if cmd.starts_with("layout ") => layout(&cmd, paused, epoch),
            _ if cmd.starts_with("shared-layout ") => shared_layout(&cmd, paused, epoch),
            "stop" => {
                drop(listener);
                let _ = client.write_all("Остановлен".as_bytes());
                return Ok(());
            }
            "headless" | "start" | "status" | "pause" | "resume" | "toggle-pause" => {
                let before = paused;
                match cmd.as_str() {
                    "pause" => paused = true,
                    "resume" => paused = false,
                    "toggle-pause" => paused = !paused,
                    _ => {}
                }
                if before != paused {
                    epoch += 1;
                }
                format!(
                    "{} · {} · без окна и трея{}{} · PID {}",
                    if paused {
                        "Пауза"
                    } else {
                        "Работает"
                    },
                    crate::editor::language().unwrap_or("—"),
                    crate::cinnamon::status_suffix(),
                    input.status(),
                    std::process::id()
                )
            }
            _ if crate::cinnamon::activation_event(&cmd) => continue,
            _ if cmd.starts_with("event ") => continue,
            _ => {
                let message = "Ошибка. Фоновый режим. Сначала выполните layout-switcher stop.";
                message.into()
            }
        };
        let _ = client.write_all(reply.as_bytes());
    }
}

// A single language tag for all connected editors, never a window, process
// identifier or text. The service lifetime and pause epoch limit its scope.
pub fn shared_layout(request: &str, paused: bool, epoch: u64) -> String {
    thread_local! {
        static LAST: std::cell::Cell<Option<(u64, &'static str)>> = const { std::cell::Cell::new(None) };
    }
    if !paused {
        let session = enabled(false, epoch);
        for language in ["EN", "RU"] {
            if request == format!("shared-layout {language} {session}") {
                LAST.set(Some((epoch, language)));
                return "ok".into();
            }
        }
        if request == format!("shared-layout get {session}")
            && let Some((saved, language)) = LAST.get()
            && saved == epoch
        {
            return language.into();
        }
    }
    "off".into()
}

pub fn layout(request: &str, paused: bool, epoch: u64) -> String {
    if !paused {
        for (from, to) in [("EN", "RU"), ("RU", "EN")] {
            if request == format!("layout {from} {to} {}", enabled(false, epoch))
                && crate::editor::language() == Some(from)
                && crate::editor::switch(to)
            {
                return "ok".into();
            }
        }
    }
    "off".into()
}

pub fn enabled(paused: bool, epoch: u64) -> String {
    if paused {
        "off".into()
    } else {
        format!("on {}-{epoch}", std::process::id())
    }
}

fn response(body: String) -> Result<String, String> {
    if body.starts_with("Ошибка.") {
        Err(body)
    } else {
        Ok(body)
    }
}

pub fn start(cmd: &str) -> Result<String, String> {
    match send(cmd) {
        Ok(res) => return response(res),
        Err(e) if e.kind() == io::ErrorKind::ConnectionRefused => {}
        Err(e) => return Err(e.to_string()),
    }
    if !session() {
        return Err("Для запуска нужна графическая сессия X11 или Wayland".into());
    }
    crate::config::Config::load()?;
    let mut child = Command::new(std::env::current_exe().map_err(|e| e.to_string())?)
        .arg(if cmd == "headless" {
            "--serve-headless"
        } else {
            "--serve"
        })
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| e.to_string())?;
    for i in 0..100 {
        std::thread::sleep(Duration::from_millis(40));
        match send(cmd) {
            Ok(s) => return response(s),
            Err(e) if e.kind() == io::ErrorKind::ConnectionRefused => {}
            Err(e) => return Err(e.to_string()),
        }
        if i >= 4 && child.try_wait().is_ok_and(|s| s.is_some()) {
            break;
        }
    }
    let _ = child.kill();
    let _ = child.wait();
    Err("Не удалось открыть сессию GTK. Для диагностики запустите layout-switcher --serve".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn test_listener() -> (UnixListener, SocketAddr) {
        let name = format!(
            "layout-ipc-test-{}-{:?}",
            std::process::id(),
            std::thread::current().id()
        );
        let addr = SocketAddr::from_abstract_name(name).unwrap();
        let listener = UnixListener::bind_addr(&addr).unwrap();
        listener.set_nonblocking(true).unwrap();
        (listener, addr)
    }

    #[test]
    fn one_way_delivery_and_bounded_frames() {
        let (listener, addr) = test_listener();
        for message in ["event undo".to_owned(), "x".repeat(8192), "x".repeat(8193)] {
            let mut socket = connect(&addr).unwrap();
            socket.write_all(message.as_bytes()).unwrap();
            drop(socket);
            assert_eq!(
                receive(&listener).map(|p| p.0),
                (message.len() <= 8192).then_some(message)
            );
        }
    }

    #[test]
    fn full_accept_queue_fails_without_waiting_for_a_reader() {
        let (listener, addr) = test_listener();
        // SAFETY: this is a live local listening socket owned only by the test.
        assert_eq!(unsafe { libc::listen(listener.as_raw_fd(), 1) }, 0);
        let _first = connect(&addr).unwrap();
        let _second = connect(&addr).unwrap();
        assert_eq!(
            connect(&addr).unwrap_err().kind(),
            io::ErrorKind::WouldBlock
        );
    }

    #[test]
    fn partial_frames_cannot_extend_the_deadline() {
        let (reader, mut writer) = UnixStream::pair().unwrap();
        reader.set_nonblocking(true).unwrap();
        let sender = std::thread::spawn(move || {
            for _ in 0..40 {
                if writer.write_all(b"x").is_err() {
                    break;
                }
                std::thread::sleep(Duration::from_millis(3));
            }
        });
        let result = read_frame::<128>(&reader, Instant::now() + Duration::from_millis(20));
        drop(reader);
        sender.join().unwrap();
        assert_eq!(result.unwrap_err().kind(), io::ErrorKind::TimedOut);
    }
}
