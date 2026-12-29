//! Exercise independent, synthetic records in fresh profiles without a display.
use serde_json::Value;
use std::fs;
use std::io::Write;
use std::os::unix::fs::{DirBuilderExt, PermissionsExt, symlink};
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};

const LINE: &str = "Вымышленная тестовая строка";
const PASS: &str = "artificial passphrase for tests";

struct Profile(PathBuf);
impl Profile {
    fn new() -> Self {
        static NEXT: AtomicU64 = AtomicU64::new(0);
        let id = NEXT.fetch_add(1, Ordering::Relaxed);
        let dir = PathBuf::from(env!("CARGO_TARGET_TMPDIR"))
            .join(format!("records-{}-{id}", std::process::id()));
        fs::DirBuilder::new().mode(0o700).create(&dir).unwrap();
        Self(dir)
    }

    fn call(&self, args: &[&str], input: &str, ok: bool) -> String {
        let mut child = Command::new(env!("CARGO_BIN_EXE_layout-switcher"))
            .env_clear()
            .env("HOME", &self.0)
            .env("XDG_CONFIG_HOME", &self.0)
            .current_dir(&self.0)
            .args(args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        if !input.is_empty() {
            child
                .stdin
                .take()
                .unwrap()
                .write_all(input.as_bytes())
                .unwrap();
        }
        let out = child.wait_with_output().unwrap();
        let text = String::from_utf8(out.stdout).unwrap();
        let err = String::from_utf8(out.stderr).unwrap();
        for channel in [&text, &err] {
            assert!(!channel.contains(LINE) && !channel.contains(PASS));
        }
        assert_eq!(out.status.success(), ok, "{args:?} {err}");
        if ok {
            assert!(err.is_empty())
        } else {
            assert!(!err.is_empty() && text.is_empty())
        }
        text
    }
    fn status(&self, name: &str) -> Value {
        serde_json::from_str(&self.call(&[name, "status"], "", true)).unwrap()
    }
    fn path(&self, name: &str) -> PathBuf {
        self.0.join("layout-switcher/records").join(name)
    }
}
impl Drop for Profile {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}
fn ciphertext(path: PathBuf) -> Vec<u8> {
    assert_eq!(
        fs::metadata(&path).unwrap().permissions().mode() & 0o777,
        0o600
    );
    let data = fs::read(path).unwrap();
    for token in [LINE, PASS] {
        assert!(!data.windows(token.len()).any(|s| s == token.as_bytes()));
    }
    data
}

#[test]
fn no_recording_by_default_and_separate_deletion() {
    let p = Profile::new();
    for db in ["history", "diary"] {
        assert_eq!(p.status(db)["enabled"], false);
        assert_eq!(p.status(db)["automatic"], false);
        p.call(&[db, "add"], LINE, false);
        assert!(!p.path(&format!("{db}.bin")).exists());
        p.call(&[db, "enable"], "", true);
    }
    p.call(&["history", "add"], LINE, false);
    assert!(!p.path("history.bin").exists());
    p.call(&["set", "history-persist", "true"], "", true);
    for db in ["history", "diary"] {
        p.call(&[db, "add"], LINE, true);
        p.call(&[db, "disable"], "", true);
        p.call(&[db, "add"], LINE, false);
        assert_eq!(p.status(db)["entries"], 1);
    }
    p.call(&["config"], "", true);
    let history = ciphertext(p.path("history.bin"));
    assert_ne!(history, ciphertext(p.path("diary.bin")));
    assert_ne!(
        ciphertext(p.path("diary.key")),
        ciphertext(p.path("history.key"))
    );
    p.call(&["diary", "clear"], "", true);
    assert!(!p.path("diary.key").exists() && !p.path("diary.bin").exists());
    assert_eq!(p.status("diary")["entries"], 0);
    assert_eq!(history, ciphertext(p.path("history.bin")));
    p.call(&["history", "clear"], "", true);
    assert_eq!(p.status("history")["entries"], 0);
}

#[test]
fn protected_diary_transfer_is_explicit_and_never_activates_recording() {
    let a = Profile::new();
    let b = Profile::new();
    a.call(&["diary", "enable"], "", true);
    a.call(&["diary", "add"], "\n", false);
    a.call(&["diary", "add"], "one\ntwo", false);
    a.call(&["diary", "add"], LINE, true);
    let file = a.0.join("sample.bin");
    let path = file.to_str().unwrap();
    a.call(&["diary", "export", path], "too short", false);
    a.call(&["diary", "export", path], PASS, true);
    let mut archive = ciphertext(file.clone());
    a.call(&["diary", "export", path], PASS, false);
    b.call(&["diary", "import", path], "different password", false);
    assert_eq!(b.status("diary")["entries"], 0);
    b.call(&["diary", "import", path], PASS, true);
    assert_eq!(b.status("diary")["entries"], 1);
    assert_eq!(b.status("diary")["enabled"], false);
    assert_eq!(b.status("history")["entries"], 0);
    assert_ne!(
        ciphertext(a.path("diary.key")),
        ciphertext(b.path("diary.key"))
    );
    let original = ciphertext(b.path("diary.bin"));
    *archive.last_mut().unwrap() ^= 1;
    fs::write(&file, archive).unwrap();
    b.call(&["diary", "import", path], PASS, false);
    assert_eq!(ciphertext(b.path("diary.bin")), original);
    b.call(&["history", "import", path], PASS, false);
}

#[test]
fn damaged_or_linked_files_are_rejected_without_overwrite() {
    let p = Profile::new();
    p.call(&["diary", "enable"], "", true);
    p.call(&["diary", "add"], LINE, true);
    let data = p.path("diary.bin");
    fs::write(&data, b"broken").unwrap();
    p.call(&["diary", "add"], LINE, false);
    assert_eq!(fs::read(&data).unwrap(), b"broken");
    p.call(&["diary", "clear"], "", true);
    let other = p.0.join("other");
    fs::write(&other, b"untouched").unwrap();
    symlink(&other, &data).unwrap();
    p.call(&["diary", "add"], LINE, false);
    p.call(&["diary", "clear"], "", true);
    assert_eq!(fs::read(other).unwrap(), b"untouched");
}

#[test]
fn persistent_history_is_bounded_and_never_part_of_a_general_profile() {
    let p = Profile::new();
    p.call(&["history", "enable"], "", true);
    p.call(&["set", "history-persist", "true"], "", true);
    for n in 0..31 {
        p.call(&["history", "add"], &format!("{LINE} {n}"), true);
    }
    assert_eq!(p.status("history")["entries"], 30);
    p.call(&["set", "history-persist", "false"], "", true);
    p.call(&["history", "add"], LINE, false);
    p.call(&["export", "profile.json"], "", true);
    let json: Value = serde_json::from_slice(&fs::read(p.0.join("profile.json")).unwrap()).unwrap();
    assert_eq!(json["config"]["options"], serde_json::json!({}));
    assert_eq!(json["config"]["lists"], serde_json::json!({}));
}

#[test]
fn explicit_history_selection_and_all_consent_combinations() {
    for diary in [true, false] {
        for history in [true, false] {
            let p = Profile::new();
            p.call(&["set", "history-persist", "true"], "", true);
            for (name, on) in [("diary", diary), ("history", history)] {
                if on {
                    p.call(&[name, "enable"], "", true);
                }
                p.call(&[name, "add"], "test-one", on);
                assert_eq!(p.status(name)["enabled"], on);
                assert_eq!(p.status(name)["entries"], usize::from(on));
            }
            p.call(&["history", "add"], "test-two", history);
            if history {
                assert_eq!(p.call(&["history", "get", "1"], "", true), "test-two\n");
                assert_eq!(p.call(&["history", "get", "2"], "", true), "test-one\n");
                p.call(&["history", "get", "0"], "", false);
                p.call(&["history", "get", "3"], "", false);
            }
            p.call(&["history", "disable"], "", true);
            p.call(&["history", "get", "1"], "", false);
            p.call(&["history", "clear"], "", true);
            assert_eq!(p.status("history")["entries"], 0);
            assert_eq!(p.status("diary")["entries"], usize::from(diary));
        }
    }
}
