//! Public commands only. No desktop, home profile, real passwords or clipboard.
use std::fs;
use std::io::Write;
use std::os::unix::fs::PermissionsExt;
use std::path::PathBuf;
use std::process::{Command, Stdio};

#[test]
fn private_diary_search_password_rotation_and_export() {
    let dir =
        PathBuf::from(env!("CARGO_TARGET_TMPDIR")).join(format!("journal-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    let run = |args: &[&str], data: &str, ok: bool| {
        let mut proc = Command::new(env!("CARGO_BIN_EXE_layout-switcher"))
            .env_clear()
            .env("HOME", &dir)
            .env("XDG_CONFIG_HOME", &dir)
            .current_dir(&dir)
            .arg("diary")
            .args(args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        proc.stdin
            .take()
            .unwrap()
            .write_all(data.as_bytes())
            .unwrap();
        let o = proc.wait_with_output().unwrap();
        let out = String::from_utf8(o.stdout).unwrap();
        let err = String::from_utf8(o.stderr).unwrap();
        assert_eq!(o.status.success(), ok, "{args:?} {err}");
        if !ok {
            assert!(out.is_empty());
        }
        assert!(!err.contains("Слово") && !err.contains("demo-pass") && !out.contains("demo-pass"));
        out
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
    fs::remove_dir_all(dir).unwrap();
}
