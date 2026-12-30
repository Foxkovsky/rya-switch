//! Exercise the real CLI across processes, always with an isolated XDG profile.
use serde_json::Value;
use std::fs;
use std::os::unix::fs::{DirBuilderExt, PermissionsExt, symlink};
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicU64, Ordering};

struct Profile(PathBuf);

#[test]
fn learn_validates_and_round_trips_personal_words() {
    let p = Profile::new();
    assert!(p.ok(&["learn", "Zig"]).contains("яшп"));
    assert!(p.ok(&["learn", "рук"]).contains("switch"));
    p.ok(&["remove", "words", "Рук"]);
    p.ok(&["learn", "zig"]);
    p.ok(&["learn", "тут"]);
    let before = p.ok(&["list", "words"]);
    assert_eq!(
        serde_json::from_str::<Value>(&before).unwrap(),
        serde_json::json!({"zig":"EN","тут":"RU"})
    );
    for bad in [
        "x",
        "ab",
        "тест word",
        "rя",
        "rust.rs",
        "zig2",
        "@foo",
        "https://rust",
        "",
    ] {
        p.fail(&["learn", bad]);
    }
    p.fail(&["put", "words", "rust", "RU"]);
    p.fail(&["learn", &"z".repeat(49)]);
    assert_eq!(before, p.ok(&["list", "words"]));
    let path = p.0.join("profile.json");
    p.ok(&["export", path.to_str().unwrap()]);
    p.ok(&["remove", "words", "zig"]);
    assert!(!p.ok(&["list", "words"]).contains("zig"));
    p.ok(&["import", path.to_str().unwrap()]);
    assert_eq!(before, p.ok(&["list", "words"]));
}

impl Profile {
    fn new() -> Self {
        static NEXT: AtomicU64 = AtomicU64::new(0);
        let id = NEXT.fetch_add(1, Ordering::Relaxed);
        let path = PathBuf::from(env!("CARGO_TARGET_TMPDIR"))
            .join(format!("config-test-{}-{id}", std::process::id()));
        fs::DirBuilder::new().mode(0o700).create(&path).unwrap();
        Self(path)
    }

    fn cli(&self) -> Command {
        let mut cmd = Command::new(env!("CARGO_BIN_EXE_layout-switcher"));
        cmd.env_clear()
            .env("HOME", &self.0)
            .env("XDG_CONFIG_HOME", self.0.join("profile"))
            .env("LANG", "C.UTF-8")
            .current_dir(&self.0)
            .stdin(Stdio::null());
        cmd
    }

    fn ok(&self, args: &[&str]) -> String {
        let res = self.cli().args(args).output().unwrap();
        assert!(
            res.status.success(),
            "{args:?}: {}",
            String::from_utf8_lossy(&res.stderr)
        );
        assert!(
            res.stderr.is_empty(),
            "{}",
            String::from_utf8_lossy(&res.stderr)
        );
        String::from_utf8(res.stdout)
            .unwrap()
            .trim_end_matches('\n')
            .to_owned()
    }

    fn fail(&self, args: &[&str]) -> String {
        let res = self.cli().args(args).output().unwrap();
        assert!(
            !res.status.success() && !res.stderr.is_empty() && res.stdout.is_empty(),
            "{args:?}"
        );
        String::from_utf8(res.stderr).unwrap()
    }

    fn config(&self) -> PathBuf {
        self.0.join("profile/layout-switcher/config.json")
    }

    fn entry(&self) -> PathBuf {
        self.0.join("profile/autostart/layout-switcher.desktop")
    }
}

impl Drop for Profile {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

#[test]
fn config_defaults_privacy_and_validation() {
    let p = Profile::new();
    for key in [
        "autostart",
        "diary",
        "history",
        "history-persist",
        "updates",
    ] {
        assert_eq!(p.ok(&["get", key]), "false");
    }
    assert_eq!(p.ok(&["get", "auto"]), "true");
    assert!(!p.entry().exists() && !p.config().exists());
    p.ok(&["set", "search-site", "private.example"]);
    p.ok(&["set", "diary-words", "2"]);
    p.ok(&["set", "sound-auto", "/tmp/private tone.wav"]);
    p.ok(&["put", "expansions", "tag", "private phrase"]);
    let summary = p.ok(&["config"]);
    assert!(!summary.contains("private") && !summary.contains("tag"));
    let parsed: Value = serde_json::from_str(&summary).unwrap();
    assert_eq!(parsed["lists"]["expansions"], 1);
    assert_eq!(parsed["options"]["diary-words"], "2");
    let before = fs::read(p.config()).unwrap();
    for (key, value) in [
        ("diary-words", "0"),
        ("learning-count", "-1"),
        ("diary-days", "65536"),
        ("auto", "private"),
        ("private", "x"),
        ("layout-ru", "none"),
        ("search-site", "https://private.example/path"),
        ("search-site", "a..b"),
        ("sound-auto", "music.wav"),
        ("sound-ru", "/home/private.txt"),
    ] {
        assert!(!p.fail(&["set", key, value]).contains("private"));
    }
    assert_eq!(fs::read(p.config()).unwrap(), before);
    assert_eq!(
        fs::metadata(p.config()).unwrap().permissions().mode() & 0o777,
        0o600
    );
    p.ok(&["reset", "diary-words"]);
    assert_eq!(p.ok(&["get", "diary-words"]), "3");
}

#[test]
fn every_list_can_be_edited_and_cleared() {
    let p = Profile::new();
    for (list, key, first, changed) in [
        ("rules", "слово", "switch", "keep"),
        ("exceptions", "xed", "auto", "all"),
        ("search-exceptions", "editor", "all", "auto"),
        ("expansions", "тст", "строка", "новая строка"),
        ("hotkeys", "search", "<Control>j", "<Shift>F12"),
    ] {
        assert_eq!(p.ok(&["list", list]), "{}");
        for value in [first, changed] {
            p.ok(&["put", list, key, value]);
            let rows: Value = serde_json::from_str(&p.ok(&["list", list])).unwrap();
            assert_eq!(rows[key], value);
        }
        p.ok(&["remove", list, key]);
        assert_eq!(p.ok(&["list", list]), "{}");
        p.fail(&["remove", list, key]);
    }
    p.fail(&["put", "exceptions", "editor", "wrong"]);
    p.fail(&["put", "rules", "typo", "unknown"]);
    p.fail(&["put", "hidden", "key", "value"]);
    p.fail(&["put", "expansions", "", "value"]);
}

#[test]
fn editor_commands_reset_independently_of_rules_and_automation() {
    let p = Profile::new();
    p.ok(&["set", "auto", "false"]);
    p.ok(&["set", "hotkeys-with-auto", "true"]);
    p.ok(&["put", "expansions", "ответ", "Ответ ({cursor})"]);
    for action in [
        "convert-word",
        "convert-selection",
        "expansion-add",
        "expansion-pick",
        "settings",
        "show",
        "diary-view",
        "toggle-sound",
        "toggle-auto",
    ] {
        p.ok(&["put", "hotkeys", action, "<Control>j"]);
        p.fail(&["put", "hotkeys", "convert", "<Control>j"]);
        p.ok(&["reset", "hotkeys"]);
        assert_eq!(p.ok(&["list", "hotkeys"]), "{}");
    }
    assert_eq!(p.ok(&["get", "auto"]), "false");
    assert_eq!(p.ok(&["get", "hotkeys-with-auto"]), "true");
    assert!(p.ok(&["list", "expansions"]).contains("Ответ ({cursor})"));
}

#[test]
fn conflicting_accelerators_do_not_replace_working_shortcuts() {
    let p = Profile::new();
    p.ok(&["put", "hotkeys", "convert", "<Control>j"]);
    p.ok(&["put", "hotkeys", "undo", "<Alt>r"]);
    let before = p.ok(&["list", "hotkeys"]);
    for binding in ["<Ctrl>J", "wrong key", "<Primary>j", "<Control>Shift_L"] {
        p.fail(&["put", "hotkeys", "undo", binding]);
        assert_eq!(p.ok(&["list", "hotkeys"]), before);
    }
    p.ok(&["remove", "hotkeys", "convert"]);
    p.ok(&["put", "hotkeys", "undo", "<Control>j"]);
}

#[test]
fn only_explicit_user_choice_changes_autostart() {
    let p = Profile::new();
    p.ok(&["set", "auto", "false"]);
    assert!(!p.entry().exists());
    for _ in 0..2 {
        p.ok(&["set", "autostart", "true"]);
        let content = fs::read_to_string(p.entry()).unwrap();
        assert!(
            content
                .lines()
                .any(|line| line.starts_with("Exec=\"") && line.ends_with("\" --autostart"))
        );
        assert_eq!(p.entry().parent().unwrap().read_dir().unwrap().count(), 1);
    }
    p.ok(&["set", "autostart", "false"]);
    assert!(!p.entry().exists());
    p.ok(&["set", "autostart", "true"]);
    p.ok(&["reset", "autostart"]);
    assert!(!p.entry().exists());
    fs::write(p.entry(), "foreign").unwrap();
    p.fail(&["set", "autostart", "true"]);
    assert_eq!(fs::read_to_string(p.entry()).unwrap(), "foreign");
    assert_eq!(p.ok(&["get", "autostart"]), "false");
}

#[test]
fn copying_requires_fresh_consent_after_disabling_or_resetting_the_diary() {
    let p = Profile::new();
    p.fail(&["set", "diary-on-copy", "true"]);
    for stop in [["diary", "disable"], ["reset", "diary"]] {
        p.ok(&["diary", "enable"]);
        assert_eq!(p.ok(&["get", "diary-on-copy"]), "false");
        p.ok(&["set", "diary-on-copy", "true"]);
        assert_eq!(p.ok(&["get", "diary-on-copy"]), "true");
        for (name, enabled) in [("diary", true), ("history", false)] {
            let status: Value = serde_json::from_str(&p.ok(&[name, "status"])).unwrap();
            assert_eq!(status["automatic"], enabled);
        }
        p.ok(&stop);
        assert_eq!(p.ok(&["get", "diary-on-copy"]), "false");
        assert_eq!(p.ok(&["get", "diary"]), "false");
    }
}

#[test]
fn import_validates_before_replacing_profile_and_preserves_local_choices() {
    let from = Profile::new();
    let to = Profile::new();
    for key in [
        "system-input",
        "autostart",
        "history",
        "history-persist",
        "diary",
        "diary-on-copy",
    ] {
        from.ok(&["set", key, "true"]);
    }
    from.ok(&["set", "indicator", "flags"]);
    from.ok(&["put", "rules", "cat", "keep"]);
    from.ok(&["put", "exceptions", "xed", "all"]);
    from.ok(&["put", "expansions", "тст", "вымышленный текст"]);
    let path = from.0.join("Профиль с пробелами.json");
    let name = path.to_str().unwrap();
    from.ok(&["export", name]);
    from.fail(&["export", name]);
    assert_eq!(
        fs::metadata(&path).unwrap().permissions().mode() & 0o777,
        0o600
    );
    let mut portable: Value = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
    to.ok(&["import", name]);
    assert_eq!(to.ok(&["get", "indicator"]), "flags");
    for list in ["rules", "exceptions", "expansions"] {
        assert_eq!(from.ok(&["list", list]), to.ok(&["list", list]));
    }
    for key in [
        "system-input",
        "autostart",
        "history",
        "history-persist",
        "diary",
        "diary-on-copy",
    ] {
        assert!(portable["config"]["options"].get(key).is_none());
        assert_eq!(to.ok(&["get", key]), "false");
    }
    assert!(!to.entry().exists());
    to.ok(&["set", "autostart", "true"]);
    to.ok(&["set", "system-input", "true"]);
    to.ok(&["import", name]);
    assert!(to.entry().is_file());
    assert_eq!(to.ok(&["get", "autostart"]), "true");
    assert_eq!(to.ok(&["get", "system-input"]), "true");
    let before = fs::read(to.config()).unwrap();
    portable["config"]["options"]["indicator"] = "invalid".into();
    for content in [
        portable.to_string(),
        "{".into(),
        r#"{"version":99,"config":{"options":{},"lists":{}}}"#.into(),
    ] {
        fs::write(&path, content).unwrap();
        to.fail(&["import", name]);
        assert_eq!(fs::read(to.config()).unwrap(), before);
    }
}

#[test]
fn concurrent_commands_keep_all_edits() {
    let p = Profile::new();
    let mut workers = Vec::new();
    for n in 0..12 {
        workers.push(
            p.cli()
                .args(["put", "rules", &format!("word-{n}"), "keep"])
                .stdout(Stdio::null())
                .spawn()
                .unwrap(),
        );
    }
    for mut child in workers {
        assert!(child.wait().unwrap().success());
    }
    let rules: Value = serde_json::from_str(&p.ok(&["list", "rules"])).unwrap();
    assert_eq!(rules.as_object().unwrap().len(), 12);
}

#[test]
fn unreadable_or_unsafe_profile_is_never_overwritten() {
    let p = Profile::new();
    p.ok(&["set", "auto", "false"]);
    let other = p.0.join("other");
    fs::rename(p.config(), &other).unwrap();
    let before = fs::read(&other).unwrap();
    symlink(&other, p.config()).unwrap();
    p.fail(&["set", "auto", "true"]);
    assert_eq!(fs::read(&other).unwrap(), before);
    fs::remove_file(p.config()).unwrap();
    fs::write(p.config(), "broken").unwrap();
    p.fail(&["reset", "auto"]);
    assert_eq!(fs::read_to_string(p.config()).unwrap(), "broken");
}

#[test]
fn existing_transliteration_survives_collision_with_default() {
    let p = Profile::new();
    p.ok(&["put", "translit", "щ", "sch"]);
    let kept = p.ok(&["list", "translit"]);
    p.fail(&["put", "translit", "щ", "a"]);
    assert_eq!(p.ok(&["list", "translit"]), kept);
}
