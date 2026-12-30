use crate::{actions, config::Config, transform};
use std::io::{self, Read};

#[derive(serde::Deserialize)]
struct Stimulus {
    id: String,
    layout: String,
    prefix: String,
    typed: String,
}

fn decision(cfg: &Config, example: Stimulus) -> Result<String, String> {
    let Stimulus {
        id,
        layout,
        prefix,
        typed,
    } = example;
    if !matches!(layout.as_str(), "RU" | "EN") {
        return Err("Укажите EN или RU".into());
    }
    let active = prefix
        .rsplit_once(char::is_whitespace)
        .map_or(prefix.as_str(), |(_, part)| part);
    let source = format!("{active}{typed}");
    let before = &prefix[..prefix.len() - active.len()];
    let (result, next) = actions::preview_with_context(
        cfg,
        &source,
        &layout,
        false,
        &actions::recent_scripts(before),
    );
    let text = format!("{before}{result}");
    Ok(serde_json::json!({"id":id,"text":text,"layout":next,"intervened":result!=source||layout!=next}).to_string())
}

pub fn filter(cmd: &str, arg: &str) -> Result<String, String> {
    let mut input = String::new();
    io::stdin()
        .read_to_string(&mut input)
        .map_err(|_| "Ожидается текст UTF-8 в stdin")?;
    match cmd {
        "case" => transform::change_case(arg, &input),
        "words" => transform::lines(&input),
        "translit" => Ok(transform::translit(&Config::load()?, &input, arg)),
        "decide" if arg == "--batch" => {
            let cfg = Config::load()?;
            let mut out = String::new();
            for (i, line) in input.lines().enumerate() {
                let item = serde_json::from_str(line)
                    .map_err(|_| format!("Ошибка формата в строке {}", i + 1))?;
                out.push_str(&decision(&cfg, item)?);
                out.push('\n');
            }
            Ok(out)
        }
        _ => {
            let (text, layout) = actions::preview(&Config::load()?, &input, arg, cmd == "convert");
            if cmd == "decide" {
                Ok(serde_json::json!({"text":text,"layout":layout}).to_string())
            } else {
                Ok(text)
            }
        }
    }
}

/// Only an explicit binding in the interactive Bash prompt can request
/// correction. Never take options, paths, command arguments or expansions.
pub fn readline() -> Result<String, String> {
    let mut word = String::new();
    io::stdin()
        .take(97)
        .read_to_string(&mut word)
        .map_err(|_| "Нужен UTF-8")?;
    let letters = |s: &str| {
        !s.is_empty()
            && s.chars()
                .all(|c| c.is_ascii_alphabetic() || matches!(c,'а'..='я'|'А'..='Я'|'ё'|'Ё'))
    };
    if word.len() > 96 || !letters(&word) {
        return Ok(String::new());
    }
    let mut cfg = Config::load()?;
    if !cfg.enabled("auto")
        || cfg
            .lists
            .get("exceptions")
            .is_some_and(|m| m.contains_key("bash") || m.contains_key("/usr/bin/bash"))
    {
        return Ok(String::new());
    }
    cfg.options.insert("expand".into(), "false".into());
    let Ok(epoch) = crate::ipc::send("enabled") else {
        return Ok(String::new());
    };
    if !epoch.starts_with("on ") {
        return Ok(String::new());
    }
    let source = if word.is_ascii() { "EN" } else { "RU" };
    let (out, next) = actions::preview(&cfg, &word, source, false);
    if out != word
        && letters(&out)
        && next != source
        && crate::ipc::send(&format!("layout {source} {next} {epoch}"))
            .as_deref()
            .is_ok_and(|s| s == "ok")
    {
        return Ok(out);
    }
    Ok(String::new())
}
