//! Bounded lookahead for a single ambiguous initial or an explicitly marked quote.
use super::{Config, convert, paired_quotes, recognition, russian, short_russian, token};

const MARKS: [char; 6] = ['!', '?', '.', ',', ':', ';'];

pub(super) fn valid_body(inner: &str) -> bool {
    inner.chars().count() <= 62
        && inner.split(' ').count() <= 8
        && inner.split(' ').all(|word| {
            !word.is_empty()
                && word.chars().all(russian)
                && word.chars().skip(1).all(char::is_lowercase)
        })
        && inner.chars().any(char::is_lowercase)
        && !inner.chars().all(|c| matches!(c, 'э' | 'Э' | ' '))
}

fn opening(word: &str) -> Option<&str> {
    word.strip_prefix('Э').or_else(|| word.strip_prefix("ББ"))
}

pub(super) fn quote_start(phrase: &str) -> bool {
    let first = phrase.split(' ').next().unwrap_or("");
    let Some(body) = opening(first) else {
        return false;
    };
    // Do not turn normal words such as Это, Эту или Экран into a preedit
    // spanning the rest of the sentence.
    valid_body(body) && !recognition::known_russian(first)
}

fn initial(word: &str, recent: &str) -> bool {
    matches!(word, "b" | "d" | "f")
        && (recent.is_empty() || recent.ends_with('r') || recent == "rre")
}

/// Empty output on the private IBus channel means "still composing".
pub(crate) fn wait_for_more(cfg: &Config, text: &str, recent: &str) -> bool {
    if !cfg.enabled("auto") || cfg.rule(text).is_some() || text.chars().count() >= 62 {
        return false;
    }
    if initial(text, recent) {
        return !short_russian(text, recent);
    }
    cfg.get("layout-en") == "us"
        && opening(text).is_some_and(valid_body)
        && text.split(' ').count() < 8
        && quote_start(text)
        && !text.split(' ').any(|w| cfg.rule(w).is_some())
}

/// Return a pair only when its second word supplies independent Russian
/// evidence. Do not transliterate arbitrary English words, paths or names.
pub(crate) fn leading_pair(cfg: &Config, head: &str, tail: &str, recent: &str) -> Option<String> {
    if !initial(head, recent)
        || !cfg.enabled("auto")
        || cfg.rule(head).is_some()
        || tail.is_empty()
        || tail.chars().count() > 48
        || cfg.rule(tail) == Some("keep")
        || super::expansion(cfg, head, "EN")
        || super::expansion(cfg, tail, "EN")
    {
        return None;
    }
    let word = tail.trim_end_matches(MARKS);
    if word.chars().count() < 2 || cfg.rule(word) == Some("keep") {
        return None;
    }
    // In a short phrase the second word can be ambiguous by itself.
    // Keep dictionary, case and explicit rule checks on both sides.
    let short = (matches!(head, "b" | "f")
        && word.len() == 3
        && word.bytes().all(|c| c.is_ascii_lowercase())
        && cfg.rule(tail).is_none()
        && cfg.rule(word).is_none())
    .then(|| convert(cfg, word, "EN"))
    .filter(|s| {
        matches!(
            s.as_str(),
            "тут"
                | "там"
                | "вот"
                | "как"
                | "где"
                | "так"
                | "что"
                | "кто"
                | "нам"
                | "вам"
        )
    })
    .filter(|s| recognition::accepts_in_phrase(cfg, word, s));
    let right = if let Some(mapped) = short {
        mapped + &tail[word.len()..]
    } else if word.chars().all(russian)
        && word.chars().skip(1).all(char::is_lowercase)
        && cfg.rule(word).is_none()
    {
        tail.to_owned()
    } else {
        // Use the ordinary recognizer, including a final comma for Б. The
        // candidate must map back to the exact input, not a template.
        let mut layout = "EN";
        let mapped = token(cfg, tail, &mut layout, "x");
        let core = mapped.trim_end_matches(MARKS);
        if layout != "RU"
            || !core.chars().all(russian)
            || convert(cfg, core, "RU") + &mapped[core.len()..] != tail
        {
            return None;
        }
        mapped
    };
    let left = convert(cfg, head, "EN");
    Some(format!("{left} {right}"))
}

pub(super) fn quoted_len(cfg: &Config, first: &str, tail: &str) -> Option<usize> {
    if opening(first).is_none() || !wait_for_more(cfg, first, "") {
        return None;
    }
    let mut phrase = first.to_owned();
    for segment in tail
        .strip_prefix(' ')?
        .split_inclusive(char::is_whitespace)
        .take(7)
    {
        let word = segment.trim_end();
        if word.is_empty()
            || word.len() > 128
            || cfg.rule(word).is_some()
            || cfg.rule(word.trim_end_matches(MARKS)).is_some()
        {
            break;
        }
        phrase.push(' ');
        phrase.push_str(word);
        if phrase.chars().count() > 64 {
            break;
        }
        if paired_quotes(&phrase, false).is_some() {
            return Some(phrase.len());
        }
        if !segment.ends_with(' ') || !word.chars().all(russian) {
            break;
        }
    }
    None
}
