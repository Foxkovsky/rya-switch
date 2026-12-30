//! Session history belongs to the resident process for this UID and profile.
//! Only explicit requests use IPC. A stopped service has no volatile records.
use super::*;
use std::time::{Duration, Instant};
use std::{cell::RefCell, collections::VecDeque};

const LIMIT: usize = 30;
// IPC replies are limited to 4096 bytes including the success marker.
const SESSION_LINE: usize = 4095;
const UNAVAILABLE: &str = "История сеанса недоступна. Запустите Layout Switcher.";
const INVALID: &str = "Укажите номер от 1 до 30.";
const ABSENT: &str = "Такой записи нет.";

thread_local! {
    static SESSION: RefCell<Option<VecDeque<Secret>>> = const { RefCell::new(None) };
    static REVISION: std::cell::Cell<u64> = const { std::cell::Cell::new(0) };
}

fn changed() {
    REVISION.set(REVISION.get().wrapping_add(1));
}

pub(crate) fn init_history_memory() {
    SESSION.set(Some(VecDeque::new()));
}

pub(crate) fn is_history_host() -> bool {
    SESSION.with_borrow(Option::is_some)
}

fn index(n: &str) -> Result<usize> {
    n.parse::<usize>()
        .ok()
        .filter(|n| (1..=LIMIT).contains(n))
        .map(|n| n - 1)
        .ok_or_else(|| INVALID.into())
}

fn serve(items: &mut VecDeque<Secret>, op: &str, paused: bool) -> Result<String> {
    let revision = || format!("{}-{}-{}", std::process::id(), REVISION.get(), items.len());
    // Called while the writer holds config.lock. Do not acquire it recursively.
    if op == "reset" || op.starts_with("reset-if ") {
        if let Some(expected) = op.strip_prefix("reset-if ")
            && (paused || expected != revision())
        {
            return Err(STALE.into());
        }
        items.clear();
        changed();
        return Ok(String::new());
    }
    // Do not block the GTK loop behind a configuration writer waiting for our
    // reset acknowledgment. Refuse concurrent reads and writes until it commits.
    let lock = File::options()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(config::storage_dir()?.join("config.lock"))
        .map_err(|_| IO)?;
    if !lock.metadata().map_err(|_| IO)?.is_file() {
        return Err(IO.into());
    }
    lock.try_lock()
        .map_err(|_| "Настройки меняются. Повторите команду.")?;
    let cfg = Config::load()?;
    if !cfg.enabled("history") || cfg.enabled("history-persist") {
        items.clear();
        changed();
        return Err("История в памяти отключена.".into());
    }
    if op == "count" {
        return Ok(items.len().to_string());
    }
    if paused {
        return Err("История сеанса недоступна на паузе.".into());
    }
    if op == "revision" {
        return Ok(revision());
    }
    if let Some(value) = op.strip_prefix("add ") {
        if !valid_line(value) || value.len() > SESSION_LINE {
            return Err("Нужна одна строка до 4095 байт.".into());
        }
        if items.len() == LIMIT {
            items.pop_back();
        }
        items.push_front(Secret(value.as_bytes().to_vec()));
        changed();
        Ok("Запись добавлена до выхода из программы.".into())
    } else if let Some(n) = op.strip_prefix("get ") {
        let line = items.get(index(n)?).ok_or(ABSENT)?;
        Ok(std::str::from_utf8(&line.0).map_err(|_| BAD)?.to_owned())
    } else {
        Err("Неизвестная команда истории.".into())
    }
}

pub(crate) fn history_memory(cmd: &str, paused: bool) -> String {
    let result = SESSION.with_borrow_mut(|session| {
        let items = session.as_mut().ok_or(UNAVAILABLE)?;
        serve(
            items,
            cmd.strip_prefix("history-memory ").ok_or(BAD)?,
            paused,
        )
    });
    match result {
        Ok(s) => format!("+{s}"),
        Err(e) => format!("-{e}"),
    }
}

fn request(op: &str) -> Result<Option<String>> {
    let cmd = format!("history-memory {op}");
    let mut reply = match crate::ipc::send(&cmd) {
        Ok(s) => s,
        Err(e) if e.kind() == io::ErrorKind::ConnectionRefused => return Ok(None),
        Err(_) => return Err(UNAVAILABLE.into()),
    };
    if reply.starts_with('+') {
        reply.remove(0);
        Ok(Some(reply))
    } else {
        Err(reply.strip_prefix('-').unwrap_or(UNAVAILABLE).into())
    }
}

pub(crate) fn reset_history_memory() -> Result<()> {
    // Settings can be modified by the resident GUI itself. Never send a
    // synchronous IPC request to our own main thread.
    if !SESSION.with_borrow_mut(|session| {
        if let Some(items) = session {
            items.clear();
            changed();
            true
        } else {
            false
        }
    }) {
        request("reset")?;
    }
    Ok(())
}

const STALE: &str = "История изменилась. Откройте список заново.";

pub(crate) struct HistorySnapshot {
    data: Secret,
    revision: String,
    persist: bool,
}

fn disk_revision(dir: &Path) -> Result<String> {
    // Both files are installed by atomic rename/link. Compare the identity
    // of the pair without decrypting the history again at confirmation.
    let mut version = String::new();
    for path in ["history.key", "history.bin"] {
        match dir.join(path).symlink_metadata() {
            Ok(meta)
                if meta.is_file()
                    && meta.mode() & 0o077 == 0
                    && meta.uid() == unsafe { libc::geteuid() } =>
            {
                version.push_str(&format!(
                    "{}/{}/{}/{}/",
                    meta.dev(),
                    meta.ino(),
                    meta.ctime(),
                    meta.ctime_nsec()
                ));
            }
            Err(e) if e.kind() == io::ErrorKind::NotFound => version.push('-'),
            _ => return Err(IO.into()),
        }
    }
    Ok(version)
}

impl HistorySnapshot {
    // Called with the writer lock held. No new entry can appear between
    // validating the user's confirmation and removing the files.
    pub(super) fn reset_if_current(&self, dir: &Path) -> Result<()> {
        let cfg = Config::load()?;
        if !cfg.enabled("history") || self.persist != cfg.enabled("history-persist") {
            return Err(STALE.into());
        }
        if self.persist {
            if self.revision != disk_revision(dir)? {
                return Err(STALE.into());
            }
            reset_history_memory()
        } else {
            request(&format!("reset-if {}", self.revision))?.ok_or(UNAVAILABLE)?;
            Ok(())
        }
    }

    pub(crate) fn lines(&self) -> Result<Vec<&str>> {
        let data = std::str::from_utf8(&self.data.0).map_err(|_| BAD)?;
        let lines: Vec<_> = data.lines().rev().take(LIMIT + 1).collect();
        if lines.len() > LIMIT {
            return Err(BAD.into());
        }
        Ok(lines)
    }

    pub(crate) fn check(&self) -> Result<()> {
        let current = if self.persist {
            let root = config::storage_dir()?;
            let _guard = records_lock(&root, true)?;
            allow_add(&Config::load()?, "history")?;
            disk_revision(&root.join("records"))?
        } else {
            request("revision")?.ok_or(UNAVAILABLE)?
        };
        if current == self.revision {
            Ok(())
        } else {
            Err(STALE.into())
        }
    }
}

pub(crate) fn history_snapshot(persist: bool) -> Result<HistorySnapshot> {
    if unsafe { sodium_init() } < 0 {
        return Err(IO.into());
    }
    if persist {
        let root = config::storage_dir()?;
        let _guard = records_lock(&root, true)?;
        allow_add(&Config::load()?, "history")?;
        let dir = root.join("records");
        directory(&dir)?;
        let revision = disk_revision(&dir)?;
        let data = match read(&dir.join("history.bin"), true, MAX + NONCE + TAG)? {
            Some(cipher) => {
                let key = read(&dir.join("history.key"), true, KEY)?.ok_or(BAD)?;
                unseal(&cipher.0, &key, false)?
            }
            None => Secret(Vec::new()),
        };
        return Ok(HistorySnapshot {
            data,
            revision,
            persist,
        });
    }
    // Each IPC call is bounded to 90 ms. Reserve the last slice for the
    // final revision check instead of multiplying the timeout by 30.
    let deadline = Instant::now() + Duration::from_millis(210);
    let revision = request("revision")?.ok_or(UNAVAILABLE)?;
    let count = revision
        .rsplit('-')
        .next()
        .and_then(|n| n.parse::<usize>().ok())
        .filter(|&n| n <= LIMIT)
        .ok_or(BAD)?;
    let mut data = Secret(Vec::with_capacity(count * (SESSION_LINE + 1)));
    for n in (1..=count).rev() {
        if Instant::now() >= deadline {
            return Err(UNAVAILABLE.into());
        }
        let line = Secret(
            request(&format!("get {n}"))?
                .ok_or(UNAVAILABLE)?
                .into_bytes(),
        );
        if !std::str::from_utf8(&line.0).is_ok_and(valid_line) {
            return Err(BAD.into());
        }
        data.0.extend_from_slice(&line.0);
        data.0.push(b'\n');
    }
    if Instant::now() >= deadline {
        return Err(UNAVAILABLE.into());
    }
    let snapshot = HistorySnapshot {
        data,
        revision,
        persist,
    };
    snapshot.check()?;
    Ok(snapshot)
}

pub(super) fn add_volatile(value: &str) -> Result<String> {
    if value.len() > SESSION_LINE {
        return Err("В истории сеанса доступна одна строка до 4095 байт.".into());
    }
    request(&format!("add {value}"))?.ok_or_else(|| UNAVAILABLE.into())
}

pub(super) fn volatile(cfg: &Config, action: &str, rest: &[&str]) -> Result<String> {
    let enabled = cfg.enabled("history");
    if action == "status" {
        let entries = if enabled {
            request("count")?
                .unwrap_or_else(|| "0".into())
                .parse::<usize>()
                .map_err(|_| BAD)?
        } else {
            0
        };
        return Ok(serde_json::json!({"enabled":enabled,"entries":entries,
            "automatic":false,"persist":false})
        .to_string());
    }
    if !enabled {
        return Err("Сначала включите историю.".into());
    }
    let reply = match (action, rest) {
        ("add", []) => {
            let line = input(false)?;
            let value = std::str::from_utf8(&line.0)
                .map_err(|_| BAD)?
                .strip_suffix('\n')
                .ok_or(BAD)?;
            return add_volatile(value);
        }
        ("get", [n]) => {
            index(n)?;
            request(&format!("get {n}"))?
        }
        _ => return Err(BAD.into()),
    };
    reply.ok_or_else(|| UNAVAILABLE.into())
}
