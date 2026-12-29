use std::io::Write;
use std::process::{Command, Stdio};
fn invoke(args: &[&str], input: &str, code: i32) -> String {
    let mut child = Command::new(env!("CARGO_BIN_EXE_layout-switcher"))
        .env_clear()
        .env("HOME", env!("CARGO_TARGET_TMPDIR"))
        .env("LANG", "C.UTF-8")
        .args(args)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    child
        .stdin
        .take()
        .unwrap()
        .write_all(input.as_bytes())
        .unwrap();
    let r = child.wait_with_output().unwrap();
    assert_eq!(
        r.status.code(),
        Some(code),
        "{args:?} {:?}",
        String::from_utf8_lossy(&r.stderr)
    );
    assert_eq!(r.stderr.is_empty(), code == 0);
    if code != 0 {
        assert!(r.stdout.is_empty())
    }
    String::from_utf8(r.stdout).unwrap()
}
#[test]
fn filters_keep_boundaries() {
    for (mode, from, text, want) in [
        (
            "convert",
            "EN",
            "ghbdtn\nGhbdtn\r\n\n🙂",
            "привет\nПривет\r\n\n🙂",
        ),
        ("convert", "RU", "руддщ\n", "hello\n"),
        ("convert", "EN", "", ""),
        ("case", "invert", "пРИВЕТ-2\nher\n", "Привет-2\nHER\n"),
        ("translit", "RU", "рук\n", "ruk\n"),
        ("translit", "EN", "privet\n", "привет\n"),
    ] {
        assert_eq!(invoke(&[mode, from], text, 0), want);
    }
    assert_eq!(
        invoke(&["words"], "42\n21-05\n21,05", 0),
        "Сорок два\nДвадцать один рубль 05 копеек\nДвадцать один рубль 05 копеек"
    );
    invoke(&["words"], "42\n1.2", 1);
}
#[test]
fn diagnostic_and_usage() {
    assert!(invoke(&["doctor"], "", 0).contains("нет графической сессии"));
    for a in [&["start", "--headless"][..], &["show"], &["start"]] {
        invoke(a, "", 3);
    }
    invoke(&["set", "auto", "maybe"], "", 1);
    invoke(&["unknown"], "", 2);
    assert_eq!(invoke(&["status"], "", 0), "Остановлен\n");
}
#[test]
fn batch_separates_prefix_and_data() {
    let out = invoke(
        &["decide", "--batch"],
        "{\"id\":\"1\",\"layout\":\"EN\",\"prefix\":\"ghbdtn \",\"typed\":\"ghbdtn \"}\n",
        0,
    );
    let response: serde_json::Value = serde_json::from_str(&out).unwrap();
    assert_eq!(
        response,
        serde_json::json!({"id":"1","text":"ghbdtn привет ","layout":"RU","intervened":true})
    );
}
#[test]
fn explicit_range_and_mixed_input() {
    let mut line = String::from("ёж🙂Ghbdtn🙂Я");
    let range = "ёж🙂".len().."ёж🙂Ghbdtn".len();
    let result = invoke(&["convert", "EN"], &line[range.clone()], 0);
    line.replace_range(range, &result);
    assert_eq!(line, "ёж🙂Привет🙂Я");
    for example in ["Ghbdtn", "g ,! 42\n🙂"] {
        let mapped = invoke(&["convert", "EN"], example, 0);
        assert_eq!(invoke(&["convert", "RU"], &mapped, 0), example);
    }
    assert_eq!(invoke(&["convert", "EN"], "Ghя3🙂", 0), "Пря3🙂");
    assert_eq!(invoke(&["case", "upper"], "ёж. a", 0), "ЁЖ. A");
    assert_eq!(invoke(&["case", "lower"], "ЁЖ. A", 0), "ёж. a");
}
