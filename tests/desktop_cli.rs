use std::{
    fs,
    path::PathBuf,
    process::{Command, Output},
};
struct Profile(PathBuf);
impl Profile {
    fn new(name: &str) -> Self {
        let path = std::env::temp_dir().join(format!("layout-{}-{name}", std::process::id()));
        fs::create_dir(&path).unwrap();
        Self(path)
    }
    fn run(&self, args: &[&str]) -> Output {
        Command::new(env!("CARGO_BIN_EXE_layout-switcher"))
            .env_clear()
            .env("HOME", &self.0)
            .env("XDG_CONFIG_HOME", &self.0)
            .env("PATH", "/usr/bin:/bin")
            .args(args)
            .output()
            .unwrap()
    }
    fn ok(&self, args: &[&str]) -> String {
        let out = self.run(args);
        assert!(out.status.success(), "{args:?} {:?}", out.stderr);
        assert!(out.stderr.is_empty());
        String::from_utf8(out.stdout).unwrap().trim().to_owned()
    }
}
impl Drop for Profile {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}
#[test]
fn no_display() {
    let p = Profile::new("headless");
    assert!(p.ok(&["--help"]).contains("Коды"));
    assert!(p.ok(&["--version"]).contains(env!("CARGO_PKG_VERSION")));
    assert_eq!(p.ok(&["status"]), "Остановлен");
    assert_eq!(p.run(&["show"]).status.code(), Some(3));
    assert_eq!(p.run(&["--unknown"]).status.code(), Some(2));
    assert_eq!(p.ok(&["status"]), "Остановлен");
}
#[test]
fn edit_profile() {
    let p = Profile::new("profile");
    p.ok(&["set", "auto", "false"]);
    let bad = p.run(&["set", "auto", "yes-please"]);
    assert!(!bad.status.success() && bad.stdout.is_empty() && !bad.stderr.is_empty());
    assert_eq!(p.ok(&["get", "auto"]), "false");
    for (name, key, value) in [
        ("exceptions", "sample", "all"),
        ("rules", "sample", "keep"),
        ("expansions", "sample", "PRIVATE"),
        ("search-exceptions", "sample", "all"),
        ("hotkeys", "search", "<Control>j"),
    ] {
        p.ok(&["put", name, key, value]);
        assert!(p.ok(&["list", name]).contains(key));
        assert!(!p.ok(&["config"]).contains("PRIVATE"));
        p.ok(&["remove", name, key]);
        assert_eq!(p.ok(&["list", name]), "{}");
    }
}
