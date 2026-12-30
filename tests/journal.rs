//! Public commands only. No desktop, home profile, real passwords or clipboard.
use std::fs;
use std::io::Write;
use std::os::fd::AsRawFd;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};

fn profile(name: &str) -> PathBuf {
    let dir = PathBuf::from(env!("CARGO_TARGET_TMPDIR"))
        .join(format!("journal-{name}-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    dir
}

fn start(dir: &Path, args: &[&str]) -> Child {
    Command::new(env!("CARGO_BIN_EXE_layout-switcher"))
        .env_clear()
        .env("HOME", dir)
        .env("XDG_CONFIG_HOME", dir)
        .current_dir(dir)
        .args(args)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap()
}

fn run_cli(dir: &Path, args: &[&str], data: &str, ok: bool) -> String {
    let mut proc = start(dir, args);
    if !data.is_empty()
        && let Err(e) = proc.stdin.take().unwrap().write_all(data.as_bytes())
    {
        // A permission error may close the pipe before reading the input.
        assert!(!ok && e.kind() == std::io::ErrorKind::BrokenPipe);
    }
    let o = proc.wait_with_output().unwrap();
    let out = String::from_utf8(o.stdout).unwrap();
    let err = String::from_utf8(o.stderr).unwrap();
    assert_eq!(o.status.success(), ok, "{args:?} {err}");
    if !ok {
        assert!(out.is_empty());
    }
    assert!(!err.contains("Слово") && !err.contains("demo-pass") && !out.contains("demo-pass"));
    out
}

#[test]
fn private_diary_search_password_rotation_and_export() {
    let dir = profile("access");
    let run = |args: &[&str], data: &str, ok: bool| {
        run_cli(&dir, &[&["diary"][..], args].concat(), data, ok)
    };
    let old = "demo-pass-12345\n";
    let new = "demo-pass-67890\n";
    run(&["enable"], "", true);
    run(&["add"], "Слово из теста", true);
    run(&["add"], "Словоформа {\\test} 🙂", true);
    run(&["password"], old, true);
    assert!(run(&["status"], "", true).contains("\"protected\":true"));
    for args in [
        &["get", "1"][..],
        &["list"],
        &["clear"],
        &["rtf", "denied.rtf"],
        &["unprotect"],
    ] {
        run(args, new, false);
    }
    assert!(!dir.join("denied.rtf").exists());
    run(&["password"], &format!("{old}{new}"), true);
    run(&["get", "2"], old, false);
    assert_eq!(run(&["get", "2"], new, true).trim(), "Слово из теста");
    let found = run(&["find", "--word"], &format!("{new}слово\n"), true);
    assert!(found.contains("Слово из теста") && !found.contains("Словоформа"));
    assert!(
        run(&["find", "--case"], &format!("{new}слово\n"), true)
            .trim()
            .is_empty()
    );
    run(&["rtf", "out.rtf"], new, true);
    run(&["rtf", "out.rtf"], new, false);
    let path = dir.join("out.rtf");
    assert_eq!(
        fs::metadata(&path).unwrap().permissions().mode() & 0o777,
        0o600
    );
    assert!(fs::read_to_string(path).unwrap().contains("\\{\\\\test\\}"));
    run(&["clear"], new, true);
    run(&["unprotect"], new, true);
    assert!(run(&["list"], "", true).trim().is_empty());
    run(&["add"], "Слово с датой", true);
    run(&["password"], new, true);
    let rows = run(&["list"], new, true);
    let day = rows.split_whitespace().nth(1).unwrap();
    for (args, password) in [
        (&["delete", day][..], new),
        (&["delete", "--confirm"], new),
        (&["delete", day, "--confirm"], old),
        (&["delete", "2026-02-29", "--confirm"], new),
        (&["delete", "2026-02-20", "2026-02-19", "--confirm"], new),
        (&["reset"], ""),
    ] {
        run(args, password, false);
        assert!(run(&["list"], new, true) == rows);
    }
    run(&["delete", day, day, "--confirm"], new, true);
    run(&["list"], "", false);
    assert!(run(&["list"], new, true).trim().is_empty());
    for args in [
        ["set", "diary-on-copy", "true"],
        ["set", "history", "true"],
        ["set", "history-persist", "true"],
    ] {
        run_cli(&dir, &args, "", true);
    }
    run_cli(&dir, &["history", "add"], "independent", true);
    assert!(!run(&["add"], "Слово для полного сброса", true).contains("отсутствует"));
    assert!(run(&["status"], "", true).contains("\"automatic\":true"));
    let records = dir.join("layout-switcher/records");
    let history =
        || ["history.bin", "history.key"].map(|file| fs::read(records.join(file)).unwrap());
    let original = history();
    let guard = records.join("diary.guard");
    fs::set_permissions(&guard, fs::Permissions::from_mode(0o644)).unwrap();
    run(&["reset", "--confirm"], "", false);
    fs::set_permissions(&guard, fs::Permissions::from_mode(0o600)).unwrap();
    assert!(run(&["list"], new, true).contains("Слово для полного сброса"));
    run(&["reset", "--confirm"], "", true);
    assert!(history() == original, "Сброс затронул файлы истории");
    for name in ["diary.bin", "diary.key", "diary.guard"] {
        assert!(!records.join(name).exists());
    }
    let status: serde_json::Value = serde_json::from_str(&run(&["status"], "", true)).unwrap();
    assert_eq!(status["entries"], 0);
    for setting in ["protected", "enabled", "automatic"] {
        assert_eq!(status[setting], false);
    }
    run(&["add"], "После сброса", false);
    assert_eq!(
        run_cli(&dir, &["get", "diary-on-copy"], "", true).trim(),
        "false"
    );
    assert_eq!(
        run_cli(&dir, &["history", "get", "1"], "", true).trim(),
        "independent"
    );
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn profile_and_link_permissions_are_consistent() {
    let dir = profile("permissions");
    let run = |args: &[&str], data: &str, ok| run_cli(&dir, args, data, ok);
    run(&["diary", "enable"], "", true);
    let root = dir.join("layout-switcher");
    let records = root.join("records");
    fs::set_permissions(&root, fs::Permissions::from_mode(0o755)).unwrap();
    run(&["diary", "add"], "sample", false);
    run(&["diary", "password"], "demo-pass-12345", false);
    assert!(!records.exists());
    fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
    run(&["diary", "add"], "sample", true);
    let linked = dir.join("other");
    fs::hard_link(records.join("diary.bin"), &linked).unwrap();
    run(&["diary", "list"], "", false);
    run(&["diary", "reset", "--confirm"], "", false);
    fs::remove_file(linked).unwrap();
    assert_eq!(run(&["diary", "get", "1"], "", true).trim(), "sample");
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn reset_cancels_waiting_commands_even_without_a_guard_or_data() {
    let dir = profile("pending");
    let run = |args: &[&str], data: &str| run_cli(&dir, args, data, true);
    run(&["diary", "enable"], "");
    run(&["diary", "add"], "sample");
    run(&["diary", "export", "saved.bin"], "demo-pass-12345");
    run(&["diary", "reset", "--confirm"], "");
    for args in [
        &["diary", "password"][..],
        &["diary", "import", "saved.bin"],
        &["diary", "add"],
    ] {
        if args[1] == "add" {
            run(&["diary", "enable"], "");
        }
        let mut proc = start(&dir, args);
        let mut input = proc.stdin.take().unwrap();
        input.write_all(b"d").unwrap();
        // Wait until the child has actually consumed the first byte. Holding
        // the writer open keeps the command pending without a timing guess.
        let deadline = Instant::now() + Duration::from_secs(5);
        loop {
            let mut count: libc::c_int = 0;
            // SAFETY: input owns the fd, count is the int required by FIONREAD.
            let rc = unsafe { libc::ioctl(input.as_raw_fd(), libc::FIONREAD, &mut count) };
            assert_eq!(rc, 0);
            if count == 0 {
                break;
            }
            assert!(Instant::now() < deadline);
            std::thread::sleep(Duration::from_millis(5));
        }
        // A regression that reads stdin under the lock must fail, not hang.
        fs::File::open(dir.join("layout-switcher/config.lock"))
            .unwrap()
            .try_lock()
            .unwrap();
        run(&["diary", "reset", "--confirm"], "");
        if args[1] == "add" {
            run(&["diary", "enable"], "");
        }
        input.write_all(b"emo-pass-12345\n").unwrap();
        drop(input);
        let result = proc.wait_with_output().unwrap();
        assert!(!result.status.success() && result.stdout.is_empty());
        assert!(String::from_utf8_lossy(&result.stderr).contains("изменились"));
        assert!(run(&["diary", "list"], "").trim().is_empty());
    }
    fs::remove_dir_all(dir).unwrap();
}
