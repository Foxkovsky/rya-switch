//! Do not expose text when no approved session is available.
use std::io::Write;
use std::process::{Command, Stdio};

#[test]
fn disconnected_client_does_not_echo_input() {
    for app in ["unknown", "code", "writer", "velocitty", "firefox"] {
        let mut h = Command::new(env!("CARGO_BIN_EXE_layout-switcher"))
            .env_clear()
            .env("XDG_CONFIG_HOME", env!("CARGO_TARGET_TMPDIR"))
            .env("HOME", env!("CARGO_TARGET_TMPDIR"))
            .args(["bridge", app, "auto"])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        h.stdin
            .take()
            .unwrap()
            .write_all(br#"{"text":"private-marker"}"#)
            .unwrap();
        let out = h.wait_with_output().unwrap();
        assert!(out.status.success());
        assert_eq!(
            String::from_utf8_lossy(&out.stdout).trim(),
            r#"{"ok":false}"#
        );
        assert!(out.stderr.is_empty());
    }
}

#[test]
fn rejects_empty_or_oversized_firefox_frames_without_plaintext_output() {
    for length in [0_u32, 16385, u32::MAX] {
        let mut h = Command::new(env!("CARGO_BIN_EXE_layout-switcher"))
            .env_clear()
            .args([
                "/tmp/org.layout_switcher.firefox.json",
                "layout-switcher@layout-switcher.local",
            ])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        h.stdin
            .take()
            .unwrap()
            .write_all(&length.to_ne_bytes())
            .unwrap();
        let out = h.wait_with_output().unwrap();
        assert!(out.status.success());
        let (header, bytes) = out.stdout.split_at(4);
        assert_eq!(
            u32::from_ne_bytes(header.try_into().unwrap()) as usize,
            bytes.len()
        );
        assert_eq!(bytes, br#"{"ok":false}"#);
        assert!(out.stderr.is_empty());
    }
}

#[test]
fn invalid_launches_do_not_start_a_service() {
    for args in [
        ["open", "writer"],
        ["open", "code"],
        ["open", "unknown"],
        ["firefox", "unknown"],
    ] {
        let out = Command::new(env!("CARGO_BIN_EXE_layout-switcher"))
            .env_clear()
            .args(args)
            .output()
            .unwrap();
        assert!(!out.status.success());
        assert!(out.stdout.is_empty());
    }
}
