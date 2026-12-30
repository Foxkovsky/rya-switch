//! Exercise the real CLI without using the user's session or configuration.
use serde_json::json;
use std::fs;
use std::os::unix::fs::{DirBuilderExt, MetadataExt};
use std::process::{Command, Stdio};

#[test]
fn shortcuts_are_atomic_idempotent_and_preserve_custom_bindings() {
    let dir = std::path::Path::new(env!("CARGO_TARGET_TMPDIR"))
        .join(format!("shortcuts-{}", std::process::id()));
    fs::DirBuilder::new().mode(0o700).create(&dir).unwrap();
    let file = dir.join("layout-switcher/config.json");
    let run = |args: &[&str], code| {
        let out = Command::new(env!("CARGO_BIN_EXE_layout-switcher"))
            .env_clear()
            .env("HOME", &dir)
            .env("XDG_CONFIG_HOME", &dir)
            .env("LANG", "C.UTF-8")
            .current_dir(&dir)
            .stdin(Stdio::null())
            .args(args)
            .output()
            .unwrap();
        assert_eq!(out.status.code(), Some(code), "{args:?} — {out:?}");
        assert_eq!(out.stderr.is_empty(), code == 0);
        String::from_utf8(out.stdout).unwrap()
    };
    let list = || serde_json::from_str::<serde_json::Value>(&run(&["list", "hotkeys"], 0)).unwrap();

    run(&["shortcuts", "unexpected"], 2);
    assert!(!file.exists());
    run(&["set", "auto", "false"], 0);
    run(&["put", "hotkeys", "pause", "<Shift><Ctrl><Alt>L"], 0);
    let before = fs::read(&file).unwrap();
    run(&["shortcuts"], 1);
    assert_eq!(fs::read(&file).unwrap(), before);
    run(&["remove", "hotkeys", "pause"], 0);
    run(&["shortcuts"], 0);
    let mut defaults = json!({
        "convert": "<Control><Alt><Shift>j",
        "undo": "<Control><Alt><Shift>k",
        "switch": "<Control><Alt><Shift>l"
    });
    assert_eq!(list(), defaults);
    run(&["put", "hotkeys", "convert", "<Control>q"], 0);
    run(&["remove", "hotkeys", "undo"], 0);
    run(&["shortcuts"], 0);
    defaults["convert"] = json!("<Control>q");
    assert_eq!(list(), defaults);
    let before = fs::metadata(&file).unwrap().ino();
    run(&["shortcuts"], 0);
    assert_eq!(fs::metadata(&file).unwrap().ino(), before);
    assert_eq!(run(&["get", "auto"], 0).trim(), "false");
    assert_eq!(list(), defaults);
    fs::remove_dir_all(dir).unwrap();
}
