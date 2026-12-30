//! A disconnected CLI must never fall back to disk for session-only text.
use std::fs;
use std::io::Write;
use std::os::unix::fs::DirBuilderExt;
use std::path::PathBuf;
use std::process::{Command, Stdio};

struct Scratch(PathBuf);

impl Drop for Scratch {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn session_without_server_cannot_reveal_or_replace_old_persistent_history() {
    let path = PathBuf::from(env!("CARGO_TARGET_TMPDIR"))
        .join(format!("clipboard-{}", std::process::id()));
    fs::DirBuilder::new().mode(0o700).create(&path).unwrap();
    let scratch = Scratch(path);
    let cli = |args: &[&str], data: &str, success: bool| {
        let mut child = Command::new(env!("CARGO_BIN_EXE_layout-switcher"))
            .env_clear()
            .current_dir(&scratch.0)
            .env("HOME", &scratch.0)
            .env("XDG_CONFIG_HOME", &scratch.0)
            .args(args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        if !data.is_empty() {
            child
                .stdin
                .take()
                .unwrap()
                .write_all(data.as_bytes())
                .unwrap();
        }
        let output = child.wait_with_output().unwrap();
        assert_eq!(output.status.success(), success, "{args:?}");
        let err = String::from_utf8(output.stderr).unwrap();
        assert!(!err.contains("sample-"));
        let reply = String::from_utf8(output.stdout).unwrap();
        if !args.starts_with(&["history", "get"]) || !success {
            assert!(!reply.contains("sample-"));
        }
        reply
    };
    cli(&["history", "enable"], "", true);
    let db = scratch.0.join("layout-switcher/records/history.bin");
    cli(&["history", "add"], "sample-volatile", false);
    assert!(!db.exists());
    cli(&["set", "history-persist", "true"], "", true);
    cli(&["history", "add"], "sample-persistent", true);
    let saved = fs::read(&db).unwrap();
    cli(&["set", "history-persist", "false"], "", true);
    cli(&["history", "add"], "sample-rejected", false);
    cli(&["history", "get", "1"], "", false);
    assert_eq!(fs::read(&db).unwrap(), saved);
    cli(&["set", "history-persist", "true"], "", true);
    assert_eq!(
        cli(&["history", "get", "1"], "", true),
        "sample-persistent\n"
    );
    cli(&["set", "history-persist", "false"], "", true);
    cli(&["history", "clear"], "", true);
    assert!(!db.exists() && !db.with_extension("key").exists());
}
