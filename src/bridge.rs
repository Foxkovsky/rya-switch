//! Small, local adapter protocol. The service sees only layout requests.
//! No typed data in process arguments, log output, network or session state.
use crate::{actions, config::Config, ipc};
use serde::Deserialize;
use serde_json::{Value, json};
use std::io::{self, Read};

#[derive(Deserialize, Default)]
#[serde(default, deny_unknown_fields)]
struct Request {
    text: String,
    title: String,
    epoch: String,
    source: String,
    layout: String,
}

fn allowed(cfg: &Config, app: &str, title: &str, auto: bool) -> bool {
    let names: &[&str] = match app {
        "code" => &[
            "code",
            "Code",
            "com.visualstudio.code",
            "/usr/share/code/code",
            "/usr/bin/code",
        ],
        "firefox" => &[
            "firefox",
            "firefox-bin",
            "org.mozilla.firefox",
            "/usr/lib/firefox/firefox",
            "/usr/lib/firefox/firefox-bin",
            "/usr/bin/firefox",
        ],
        "writer" => &[
            "writer",
            "libreoffice",
            "soffice",
            "soffice.bin",
            "org.libreoffice.LibreOffice",
            "/usr/bin/libreoffice",
            "/usr/lib/libreoffice/program/soffice.bin",
        ],
        "velocitty" => &[
            "velocitty",
            "bash",
            "/usr/bin/bash",
            "/bin/bash",
            "/usr/bin/velocitty",
        ],
        _ => return false,
    };
    if auto && !cfg.enabled("auto") {
        return false;
    }
    !cfg.lists.get("exceptions").is_some_and(|map| {
        map.iter().any(|(key, mode)| {
            if mode != "all" && !auto {
                return false;
            }
            if let Some(part) = key.strip_prefix("title:") {
                return title.is_empty() || title.contains(part);
            }
            if let Some(dir) = key.strip_prefix("dir:") {
                return names
                    .iter()
                    .any(|n| std::path::Path::new(n).starts_with(dir));
            }
            names.contains(&key.strip_prefix("id:").unwrap_or(key))
        })
    })
}

pub(crate) fn state(paused: bool, epoch: u64) -> String {
    if !paused && let Some(language) = crate::editor::language() {
        return format!("{language} {}", ipc::enabled(false, epoch));
    }
    "off".into()
}

fn run(app: &str, action: &str, request: Request) -> Option<Value> {
    let Request {
        text,
        title,
        epoch,
        source,
        layout,
    } = request;
    let mut cfg = Config::load().ok()?;
    let automatic = matches!(action, "auto" | "early");
    if title.len() > 4096
        || !allowed(&cfg, app, &title, automatic)
        || (matches!(action, "word" | "selection") && !cfg.hotkeys_enabled())
    {
        return None;
    }
    let snapshot = ipc::send("bridge-state").ok()?;
    let (active, session) = snapshot.split_once(' ')?;
    if !matches!(active, "RU" | "EN")
        || !session.starts_with("on ")
        || (!epoch.is_empty() && session != epoch)
    {
        return None;
    }
    if action == "switch" {
        if epoch.is_empty() || active != source || !matches!(layout.as_str(), "RU" | "EN") {
            return None;
        }
        if active != layout
            && ipc::send(&format!("layout {active} {layout} {session}")).ok()? != "ok"
        {
            return None;
        }
        return Some(json!({"ok":true,"text":"","source":active,"layout":layout,"epoch":session}));
    }
    let (result, mut next) = match action {
        "check" => (String::new(), active.to_string()),
        "auto" | "early" | "selection" | "word" => {
            let selection = action == "selection";
            if text.trim().is_empty()
                || text.chars().count() > if selection { 1024 } else { 128 }
                || text
                    .chars()
                    .any(|c| c.is_control() && !(selection && matches!(c, '\n' | '\t' | '\r')))
                || (!selection && text.chars().any(char::is_whitespace))
            {
                return None;
            }
            if app == "velocitty" {
                cfg.options.insert("expand".into(), "false".into());
                if !text
                    .chars()
                    .all(|c| c.is_ascii_alphabetic() || matches!(c,'а'..='я'|'А'..='Я'|'ё'|'Ё'|' '))
                {
                    return None;
                }
            }
            if action == "early" {
                actions::early(&cfg, &text, active)?
            } else {
                actions::preview(&cfg, &text, active, !automatic)
            }
        }
        _ => return None,
    };
    if (action == "selection" && !cfg.enabled("switch-selection")) || result == text {
        next = active.to_string();
    }
    if result.len() > 8192 || (action != "check" && ipc::send("bridge-state").ok()? != snapshot) {
        return None;
    }
    Some(json!({"ok":true,"text":result,"source":active,"layout":next,"epoch":session}))
}

pub(crate) fn dispatch(app: &str, action: &str, bytes: &[u8]) -> Value {
    serde_json::from_slice(bytes)
        .ok()
        .and_then(|req| run(app, action, req))
        .unwrap_or_else(|| json!({"ok":false}))
}

pub(crate) fn command(app: &str, action: &str) -> Result<String, String> {
    let mut bytes = Vec::new();
    if io::stdin().take(16385).read_to_end(&mut bytes).is_err() || bytes.len() > 16384 {
        return Ok(json!({"ok":false}).to_string());
    }
    Ok(dispatch(app, action, &bytes).to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn honors_explicit_and_automatic_exclusions() {
        let mut cfg = Config::default();
        for app in ["firefox", "code", "writer", "velocitty"] {
            assert!(allowed(&cfg, app, "test", true));
        }
        cfg.lists.insert(
            "exceptions".into(),
            [
                ("libreoffice".into(), "all".into()),
                ("title:secret".into(), "auto".into()),
                ("dir:/usr/share/code".into(), "all".into()),
            ]
            .into(),
        );
        assert!(!allowed(&cfg, "code", "test", false));
        assert!(!allowed(&cfg, "writer", "test", false));
        assert!(!allowed(&cfg, "firefox", "secret", true));
        assert!(!allowed(&cfg, "velocitty", "", true));
        assert!(allowed(&cfg, "firefox", "secret", false));
        assert!(!allowed(&cfg, "unknown", "test", false));
    }
}
