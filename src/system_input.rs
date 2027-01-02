//! Optional per-session IBus connection. Only this process's private socket
//! carries the bounded candidate. The regular service socket only sees layout
//! commands, as with the other adapters. No keys are read from input devices.
use crate::{actions, config::Config, ipc};
use serde::Deserialize;
use std::io::{BufRead, BufReader, Read, Write};
use std::os::fd::OwnedFd;
use std::os::unix::net::UnixStream;
use std::process::{Child, Command, Stdio};
use std::sync::{
    Arc,
    atomic::{AtomicU8, Ordering},
};
use std::time::{Duration, Instant};

const STARTING: u8 = 1;
const ACTIVE: u8 = 2;
const FAILED: u8 = 3;
const OTHER: u8 = 4;
const RELEASED: u8 = 5;
const SUSPENDED: u8 = 6;

#[derive(Default)]
pub(crate) struct SystemInput {
    requested: bool,
    state: Arc<AtomicU8>,
    process: Option<(Child, UnixStream)>,
    rendered: u8,
}

impl SystemInput {
    pub fn status(&self) -> &'static str {
        match self.state.load(Ordering::Acquire) {
            STARTING => " · IBus подключается",
            ACTIVE => " · IBus подключён",
            FAILED => " · IBus недоступен",
            OTHER => " · IBus занят другим методом ввода",
            SUSPENDED => " · IBus приостановлен",
            RELEASED => " · IBus переключён пользователем",
            _ => "",
        }
    }

    pub fn update(&mut self, requested: bool) -> bool {
        if self.requested != requested {
            self.stop();
            self.requested = requested;
            if requested {
                self.state = Arc::new(AtomicU8::new(STARTING));
                match launch(self.state.clone()) {
                    Ok(p) => self.process = Some(p),
                    Err(_) => self.state.store(FAILED, Ordering::Release),
                }
            } else {
                self.state = Arc::default();
            }
        }
        if let Some((child, _)) = &mut self.process
            && let Ok(Some(exit)) = child.try_wait()
        {
            self.process = None;
            self.state.store(
                match exit.code() {
                    Some(4) => OTHER,
                    Some(5) => RELEASED,
                    _ => FAILED,
                },
                Ordering::Release,
            );
        }
        let now = self.state.load(Ordering::Acquire);
        std::mem::replace(&mut self.rendered, now) != now
    }

    fn stop(&mut self) {
        if let Some((mut child, channel)) = self.process.take() {
            // HUP also releases the engine if the parent is killed.
            let _ = channel.shutdown(std::net::Shutdown::Both);
            let until = Instant::now() + Duration::from_millis(1450);
            while Instant::now() < until {
                if let Ok(Some(_)) = child.try_wait() {
                    return;
                }
                std::thread::sleep(Duration::from_millis(10));
            }
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

impl Drop for SystemInput {
    fn drop(&mut self) {
        self.stop();
    }
}

pub(crate) fn state(paused: bool, epoch: u64) -> String {
    if !paused
        && (crate::editor::diagnostic_x11().is_some_and(|(_, pair)| pair)
            || crate::cinnamon::has_pair())
    {
        crate::bridge::state(false, epoch)
    } else {
        "off".into()
    }
}

fn launch(state: Arc<AtomicU8>) -> std::io::Result<(Child, UnixStream)> {
    let (parent, python) = UnixStream::pair()?;
    let mut pipe = BufReader::new(parent.try_clone()?);
    let mut child = Command::new("/usr/bin/python3")
        .args(["-I", "-B", "-c", include_str!("ibus.py")])
        .stdin(OwnedFd::from(python.try_clone()?))
        .stdout(OwnedFd::from(python))
        .stderr(Stdio::null())
        .spawn()?;
    let thread = std::thread::Builder::new()
        .name("ibus".into())
        .spawn(move || {
            let mut pending: Option<(String, &str, Instant)> = None;
            let mut profile = InputProfile::default();
            loop {
                let mut line = String::new();
                if pipe.by_ref().take(4097).read_line(&mut line).is_err()
                    || !line.ends_with('\n')
                    || line.len() > 4096
                {
                    break;
                }
                if line == "suspended\n" {
                    state.store(SUSPENDED, Ordering::Release);
                    continue;
                }
                if line == "ready\n" {
                    state.store(ACTIVE, Ordering::Release);
                    continue;
                }
                if line == "applied\n" {
                    if let Some((command, event, when)) = pending.take()
                        && when.elapsed() < Duration::from_millis(300)
                        && ipc::send(&command).is_ok_and(|s| s == "ok")
                    {
                        ipc::event(event);
                    }
                    continue;
                }
                pending = None;
                let result = serde_json::from_str::<Request>(&line)
                    .ok()
                    .and_then(|r| decide(r, &mut pending, &mut profile));
                if writeln!(pipe.get_mut(), "{}", serde_json::json!(result)).is_err() {
                    break;
                }
            }
        });
    if let Err(e) = thread {
        let _ = child.kill();
        let _ = child.wait();
        return Err(e);
    }
    Ok((child, parent))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    app: String,
    op: String,
    word: String,
    session: String,
    #[serde(default)]
    recent: String,
}

// A direct toolkit client and its Wayland app ID can name the same program.
fn application_id(name: &str) -> &str {
    match name {
        "com.microsoft.vscode" => "code",
        "chatgpt" | "com.openai.chatgpt" | "com.openai.codex" => "codex",
        "chromium-browser" | "org.chromium.chromium" => "chromium",
        "google-chrome" | "com.google.chrome" => "chrome",
        "firefox-bin" | "org.mozilla.firefox" => "firefox",
        _ => name,
    }
}

fn allowed(cfg: &Config, app: &str, auto: bool) -> bool {
    if !cfg.enabled("system-input")
        || app.is_empty()
        || app.len() > 160
        || !app
            .chars()
            .all(|c| c.is_alphanumeric() || "._-".contains(c))
        || (auto && !cfg.enabled("auto"))
        || (!auto && !cfg.hotkeys_enabled())
    {
        return false;
    }
    // IBus supplies a client name, not a trusted title, directory or app ID.
    // Unknown matches fail closed, including anonymous toolkit clients.
    let app = app.to_ascii_lowercase();
    !cfg.lists.get("exceptions").is_some_and(|map| {
        map.iter().any(|(key, mode)| {
            (auto || mode == "all")
                && (key.contains(':')
                    || key.starts_with('/')
                    || application_id(&app) == application_id(&key.to_ascii_lowercase())
                    || app == "unknown")
        })
    })
}

fn word_keys(word: &str) -> bool {
    let mut english = false;
    let mut russian = false;
    for c in word.chars() {
        match c {
            'a'..='z' | 'A'..='Z' => english = true,
            'А'..='я' | 'ё' | 'Ё' => russian = true,
            _ if "`~[]{};:'\",.<>".contains(c) => continue,
            _ => return false,
        }
    }
    (english && !russian) || (russian && !english && word.chars().all(char::is_alphabetic))
}

fn corrected(
    cfg: &Config,
    word: &str,
    active: &str,
    op: &str,
    recent: &str,
) -> Option<(String, String)> {
    if !(1..=64).contains(&word.chars().count())
        || recent.len() > 3
        || !recent.bytes().all(|c| matches!(c, b'r' | b'e' | b'x'))
    {
        return None;
    }
    let auto = op == "space";
    if let Some((head, tail)) = word.split_once(' ') {
        if auto && let Some(result) = actions::leading_pair(cfg, head, tail, recent) {
            return Some((result, "RU".into()));
        }
        if matches!(op, "undo-prefix" | "undo-pair")
            && active == "RU"
            && matches!(head, "и" | "в" | "а")
            && !tail.contains(' ')
        {
            let original = actions::preview(cfg, head, "RU", true).0;
            if op == "undo-prefix" {
                return Some((format!("{original} {tail}"), active.into()));
            }
            let core = tail.trim_end_matches(actions::MARKS);
            let (rest, layout) = actions::preview(cfg, core, "RU", true);
            return Some((format!("{original} {rest}{}", &tail[core.len()..]), layout));
        }
    }
    // The frontend has already matched the exact prior edit, cursor, client
    // and expiry for undo. Delimiters change neither the language nor the body.
    if op == "undo"
        && active == "RU"
        && let Some(original) = actions::paired_quotes(word, true)
    {
        return (original.chars().count() <= 64).then(|| (original, active.into()));
    }
    if auto
        && active == "RU"
        && cfg.enabled("auto")
        && cfg.get("layout-en") == "us"
        && cfg.rule(word.trim_end_matches(actions::MARKS)).is_none()
        && !word.split(' ').any(|w| cfg.rule(w).is_some())
        && let Some(quoted) = actions::paired_quotes(word, false)
    {
        return Some((quoted, active.into()));
    }
    if auto
        && actions::wait_for_more(cfg, word, recent)
        && ((active == "EN" && matches!(word, "b" | "d" | "f"))
            || (active == "RU" && word.starts_with(['Э', 'Б'])))
    {
        return Some((String::new(), active.into()));
    }
    // On automatic undo all marks following the corrected letters are
    // literal. For a manual conversion a final key can itself encode a
    // letter (Воронеж -> Djhjyt;), so preserve the full physical mapping.
    let input = if op == "undo" {
        word.trim_end_matches(actions::MARKS)
    } else {
        word
    };
    let keys = if auto {
        input.trim_end_matches(actions::MARKS)
    } else {
        input
    };
    if !word_keys(keys) {
        return None;
    }
    // Preview the full token before deciding which marks to keep. In
    // "[kt,," the first comma is Б and only the second is punctuation.
    let has_symbols = !keys.chars().all(char::is_alphabetic);
    // The frontend has already matched the exact manual edit. Its inverse
    // must not depend on the dictionary or the automatic mode setting.
    let force = op == "undo-manual" || (!auto && !has_symbols);
    let (mut replacement, next) = actions::preview_with_context(cfg, input, active, force, recent);
    let core = if auto {
        replacement.trim_end_matches(actions::MARKS)
    } else {
        &replacement
    };
    if replacement == input
        || next == active
        || !matches!(next.as_str(), "RU" | "EN")
        || (has_symbols && !core.chars().all(|c| matches!(c, 'А'..='я' | 'ё' | 'Ё')))
        || actions::preview(cfg, core, &next, true).0 + &replacement[core.len()..] != input
    {
        return None;
    }
    replacement.push_str(&word[input.len()..]);
    Some((replacement, next))
}

#[derive(Default)]
struct InputProfile {
    changes: crate::config::ProfileChanges,
    cfg: Config,
}

fn decide(
    r: Request,
    pending: &mut Option<(String, &'static str, Instant)>,
    profile: &mut InputProfile,
) -> Option<(String, String)> {
    if let Some(mut updated) = profile.changes.poll().ok()? {
        // The global input path never expands templates or changes case.
        for key in ["expand", "caps-lock", "double-caps", "double-space"] {
            updated.options.insert(key.into(), "false".into());
        }
        profile.cfg = updated;
    }
    let cfg = &profile.cfg;
    let auto = matches!(r.op.as_str(), "space" | "begin");
    if !allowed(cfg, &r.app, auto)
        || !matches!(
            r.op.as_str(),
            "space" | "manual" | "undo" | "undo-manual" | "undo-prefix" | "undo-pair" | "begin"
        )
        || (r.op == "begin" && !r.word.is_empty())
    {
        return None;
    }
    let snapshot = ipc::send("system-state").ok()?;
    let (active, session) = snapshot.split_once(' ')?;
    if !matches!(active, "RU" | "EN")
        || !session.starts_with("on ")
        || ((!r.session.is_empty() || r.op.starts_with("undo")) && r.session != session)
    {
        return None;
    }
    if r.op == "begin" {
        return Some((active.into(), session.into()));
    }
    let (replacement, next) = corrected(cfg, &r.word, active, &r.op, &r.recent)?;
    if !profile.changes.unchanged().ok()? || ipc::send("system-state").ok()? != snapshot {
        return None;
    }
    if active == next {
        return Some((replacement, session.to_string()));
    }
    // Cinnamon replaces its IBus engine on a layout change. A switch
    // between DeleteSurroundingText and CommitText can drop the latter.
    // Wait for the focused client transaction to be flushed first.
    *pending = Some((
        format!("layout {active} {next} {session}"),
        if auto {
            "auto"
        } else if r.op.starts_with("undo") {
            "undo"
        } else {
            "convert"
        },
        Instant::now(),
    ));
    Some((replacement, session.to_string()))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn short_words_and_reversible_quotes() {
        let cfg = Config::default();
        let auto = |w: &str, l: &str, hint: &str| corrected(&cfg, w, l, "space", hint);
        for (src, dst) in [
            ("щзутсщву", "opencode"),
            ("вуузыуул", "deepseek"),
            ("кгые", "rust"),
        ] {
            assert_eq!(auto(src, "RU", ""), Some((dst.into(), "EN".into())));
            assert_eq!(auto(dst, "EN", ""), None);
            assert_eq!(auto(&format!("{src}x"), "RU", ""), None);
        }
        assert_eq!(auto("b", "EN", "rre"), Some(("и".into(), "RU".into())));
        assert_eq!(auto("jn", "EN", ""), Some(("от".into(), "RU".into())));
        assert_eq!(
            auto(",scnhsq", "EN", ""),
            Some(("быстрый".into(), "RU".into()))
        );
        for hint in ["e", "x", "ree", "r!r", "rrrr", "β"] {
            assert_eq!(auto("b", "EN", hint), None);
        }
        for (src, dst) in [("ЭотЭ", "\"от\""), ("ББсловоЮЮ,", "«слово»,")] {
            assert_eq!(auto(src, "RU", ""), Some((dst.into(), "RU".into())));
            assert_eq!(
                corrected(&cfg, dst, "RU", "undo", ""),
                Some((src.into(), "RU".into()))
            );
            assert_eq!(auto(dst, "RU", ""), None);
            assert_eq!(auto(src, "EN", ""), None);
        }
    }

    #[test]
    fn bounded_lookahead_and_undo() {
        let cfg = Config::default();
        for (text, lang) in [("b", "EN"), ("d", "EN"), ("f", "EN"), ("Эя напишу в", "RU")]
        {
            assert_eq!(
                corrected(&cfg, text, lang, "space", ""),
                Some((String::new(), lang.into()))
            );
        }
        for (text, lang) in [
            ("Это", "RU"),
            ("Эта", "RU"),
            ("b test", "EN"),
            ("d file.txt", "EN"),
        ] {
            assert_eq!(corrected(&cfg, text, lang, "space", ""), None, "{text}");
        }
        for (src, lang, output, undo) in [
            (
                "Эя напишу в кавычкахЭ",
                "RU",
                "\"я напишу в кавычках\"",
                "undo",
            ),
            ("b rfr", "EN", "и как", "undo-pair"),
            ("f nen", "EN", "а тут", "undo-pair"),
            ("f тут", "RU", "а тут", "undo-prefix"),
            ("b rfr,", "EN", "и как,", "undo-pair"),
            ("b rfr?!", "EN", "и как?!", "undo-pair"),
            ("b [kt,", "EN", "и хлеб", "undo-pair"),
            ("b [kt,,…", "EN", "и хлеб,…", "undo-pair"),
            ("d начале", "RU", "в начале", "undo-prefix"),
        ] {
            assert_eq!(
                corrected(&cfg, src, lang, "space", ""),
                Some((output.into(), "RU".into()))
            );
            assert_eq!(
                corrected(&cfg, output, "RU", undo, ""),
                Some((src.into(), lang.into()))
            );
        }
    }

    #[test]
    fn ibus_keeps_trailing_marks_in_both_directions_and_on_undo() {
        let cfg = Config::default();
        for (src, from, dst, to) in [
            ("ghbdtn", "EN", "привет", "RU"),
            ("руддщ", "RU", "hello", "EN"),
            ("[kt,", "EN", "хлеб", "RU"),
            ("Djhjyt;", "EN", "Воронеж", "RU"),
            ("lj;lm", "EN", "дождь", "RU"),
        ] {
            for marks in ["!", "?", ",", ".", ":", ";", "...", "…", "?!", "!..", "…?!"] {
                let before = format!("{src}{marks}");
                let after = format!("{dst}{marks}");
                assert_eq!(
                    corrected(&cfg, &before, from, "space", ""),
                    Some((after.clone(), to.into())),
                    "{before}"
                );
                assert_eq!(
                    corrected(&cfg, &after, to, "undo", ""),
                    Some((before, from.into())),
                    "{after}"
                );
            }
        }
    }

    #[test]
    fn ibus_marks_preserve_context_rules_and_token_boundaries() {
        let mut cfg = Config::default();
        assert_eq!(
            corrected(&cfg, "b,", "EN", "space", "rre"),
            Some(("и,".into(), "RU".into()))
        );
        assert_eq!(corrected(&cfg, "b,", "EN", "space", "e"), None);
        for token in [
            "ghbdtn.com!",
            "file.ghbdtn,",
            "ghbdtn?arg",
            "ghbdtn…com",
            "ghб!",
            "hello?!",
        ] {
            assert_eq!(corrected(&cfg, token, "EN", "space", ""), None, "{token}");
        }
        let marks = "!".repeat(58);
        assert_eq!(
            corrected(&cfg, &format!("ghbdtn{marks}"), "EN", "space", ""),
            Some((format!("привет{marks}"), "RU".into()))
        );
        assert_eq!(
            corrected(&cfg, &format!("ghbdtn{marks}!"), "EN", "space", ""),
            None
        );
        let rules = cfg.lists.entry("rules".into()).or_default();
        rules.insert("ghbdtn".into(), "keep".into());
        rules.insert("[kt,".into(), "keep".into());
        for token in ["ghbdtn?!", "[kt,!"] {
            assert_eq!(corrected(&cfg, token, "EN", "space", ""), None, "{token}");
        }
    }

    #[test]
    fn ibus_accepts_russian_letter_keys_and_undo_but_preserves_structured_input() {
        let cfg = Config::default();
        for (src, dst) in [
            ("hf,jnftn", "работает"),
            ("[kt,", "хлеб"),
            ("lj;lm", "дождь"),
            ("vj;yj", "можно"),
            ("'nj", "это"),
            ("crf;b", "скажи"),
        ] {
            assert_eq!(
                corrected(&cfg, src, "EN", "space", ""),
                Some((dst.into(), "RU".into())),
                "{src}"
            );
            assert_eq!(
                corrected(&cfg, dst, "RU", "undo", ""),
                Some((src.into(), "EN".into())),
                "{dst}"
            );
        }
        for value in [
            "file.ghbdtn",
            "git",
            "her",
            "ghbdtn.com",
            "x/y",
            "ghbdtn@site",
            "x1",
            "[]",
            "тест,",
            "ghб",
            "hello,",
            "don't",
            "сфе",
        ] {
            assert_eq!(corrected(&cfg, value, "EN", "space", ""), None, "{value}");
        }
    }

    #[test]
    fn manual_command_does_not_convert_file_names_or_trailing_separators() {
        let cfg = Config::default();
        for input in [
            "file.ghbdtn",
            "ghbdtn,",
            "ghbdtn.com",
            "hello,",
            "ghbdtn?!",
            "руддщ.",
        ] {
            assert!(corrected(&cfg, input, "EN", "manual", "").is_none());
        }
        assert_eq!(
            corrected(&cfg, "hf,jnftn", "EN", "manual", "").unwrap().0,
            "работает"
        );
        let mut cfg = cfg;
        cfg.options.insert("auto".into(), "false".into());
        for (before, after) in [("хлеб", "[kt,"), ("Воронеж", "Djhjyt;")] {
            assert_eq!(
                corrected(&cfg, before, "RU", "manual", ""),
                Some((after.into(), "EN".into()))
            );
            assert_eq!(
                corrected(&cfg, after, "EN", "undo-manual", ""),
                Some((before.into(), "RU".into()))
            );
        }
    }

    #[test]
    fn ibus_is_local_opt_in_and_respects_unresolved_exceptions() {
        let mut cfg = Config::default();
        assert!(!allowed(&cfg, "xed", true));
        cfg.options.insert("system-input".into(), "true".into());
        assert!(allowed(&cfg, "xed", true));
        let set = |cfg: &mut Config, k: &str, m: &str| {
            cfg.lists
                .insert("exceptions".into(), [(k.to_owned(), m.to_owned())].into());
        };
        set(&mut cfg, "xed", "auto");
        assert!(!allowed(&cfg, "xed", true));
        assert!(allowed(&cfg, "xed", false));
        assert!(allowed(&cfg, "other", true));
        assert!(!allowed(&cfg, "unknown", true));
        for (alias, name) in [
            ("com.microsoft.VSCode", "code"),
            ("ChatGPT", "Codex"),
            ("org.mozilla.firefox", "firefox-bin"),
            ("Chromium-browser", "chromium"),
            ("Google-Chrome", "chrome"),
        ] {
            set(&mut cfg, alias, "all");
            assert!(!allowed(&cfg, name, true));
            set(&mut cfg, name, "all");
            assert!(!allowed(&cfg, alias, false));
            assert!(allowed(&cfg, "unrelated", true));
        }
        for key in ["title:hidden", "dir:/opt", "id:org.example", "/usr/bin/xed"] {
            set(&mut cfg, key, "all");
            assert!(!allowed(&cfg, "xed", false));
        }
    }
}
