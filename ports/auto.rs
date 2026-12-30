//! Decide on the completed token at the caret. Never return an edit for an
//! entire document or retain a reference to the host's UTF-16 buffer.
use super::keyboard;
#[path = "../src/actions/preview/decision.rs"]
mod decision;

type Known = unsafe extern "C" fn(word: *const u16, ru: i32) -> i32;
const MARKS: [char; 6] = ['!', '?', '.', ',', ':', ';'];

// A small set of common unambiguous targets for hosts without both language
// packs. This is consulted only after the shared script, case and shape checks.
fn fallback(target: &str) -> bool {
    matches!(
        target.to_lowercase().as_str(),
        "привет"
            | "мир"
            | "здравствуйте"
            | "спасибо"
            | "пожалуйста"
            | "добрый"
            | "утро"
            | "вечер"
            | "день"
            | "сегодня"
            | "завтра"
            | "сейчас"
            | "хорошо"
            | "работает"
            | "работаю"
            | "проверка"
            | "раскладка"
            | "клавиатура"
            | "программа"
            | "текст"
            | "слово"
            | "дождь"
            | "хлеб"
            | "трактор"
            | "париж"
            | "воронеж"
            | "начале"
            | "кодексе"
            | "как"
            | "оно"
            | "дела"
            | "можно"
            | "hello"
            | "world"
            | "good"
            | "morning"
            | "thanks"
            | "please"
            | "welcome"
            | "keyboard"
            | "layout"
            | "switch"
            | "windows"
            | "english"
            | "russian"
            | "computer"
            | "message"
            | "example"
            | "language"
            | "testing"
            | "working"
    )
}

fn token(
    input: &str,
    from_ru: bool,
    head: Option<&str>,
    known: &impl Fn(&str, bool) -> Option<bool>,
) -> Option<String> {
    let mapped: String = input
        .chars()
        .map(keyboard::mapper(from_ru, false, false))
        .collect();
    let contextual = matches!(head, Some("b" | "f"))
        && matches!(
            mapped.as_str(),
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
        );
    let choice = decision::candidate(input, &mapped, !from_ru, false, contextual)?;
    let source = known(choice.original, from_ru);
    // Windows 11 reports "[kt" as correctly spelled because it ignores
    // the bracket and recognizes "kt". For a known Russian word bounded
    // by two letter keys like Х and Б, that verdict covers only the middle.
    let bounded = !from_ru
        && input.starts_with('[')
        && input.ends_with([',', '.', ';', ':'])
        && fallback(&mapped);
    if source == Some(true) && !bounded {
        return None;
    }
    if choice.trusted {
        return Some(mapped);
    }
    let accept = match (source, known(&mapped, !from_ru)) {
        (_, Some(false)) => false,
        (Some(false), Some(true)) => true,
        _ => contextual || fallback(&mapped),
    };
    accept.then_some(mapped)
}

fn russian(word: &str) -> bool {
    !word.is_empty() && word.chars().all(|c| matches!(c, 'А'..='я' | 'ё' | 'Ё'))
}

// Keep only a script hint for the preceding three tokens. A variable, drive
// letter or shortcut in ordinary prose must not be interpreted as a preposition.
fn recent(prefix: &str) -> String {
    prefix
        .split_whitespace()
        .rev()
        .take(3)
        .map(|part| {
            let word = part.trim_end_matches(MARKS);
            match word.to_lowercase().as_str() {
                "class"
                | "function"
                | "функция"
                | "кнопка"
                | "const"
                | "return"
                | "print"
                | "план"
                | "диск"
                | "вариант"
                | "буква"
                | "клавиша"
                | "переменная"
                | "витамин" => 'x',
                _ if russian(word) => 'r',
                _ if word.len() >= 5 && word.bytes().all(|c| c.is_ascii_alphabetic()) => 'e',
                _ => 'x',
            }
        })
        .collect()
}

fn preceding_initial(prefix: &str) -> Option<&str> {
    let before = prefix.strip_suffix([' ', '\u{a0}'])?;
    let head = before.rsplit(char::is_whitespace).next()?;
    if !matches!(head, "b" | "d" | "f") {
        return None;
    }
    let hint = recent(before.strip_suffix(head)?);
    (hint.is_empty() || hint.starts_with('r') || hint == "err").then_some(head)
}

fn decide(
    line: &str,
    from_ru: bool,
    known: &impl Fn(&str, bool) -> Option<bool>,
) -> Option<(usize, String)> {
    // Contenteditable editors may materialize a typed space as NBSP.
    // Preserve each separator, including a different one after an initial.
    let end = line.chars().next_back()?;
    let body = line.strip_suffix([' ', '\u{a0}'])?;
    let part = body.rsplit(char::is_whitespace).next()?;
    let word = part.trim_end_matches(MARKS);
    if word.is_empty() || part.chars().count() > 48 || word.contains(['@', '/', '\\', '_']) {
        return None;
    }
    let prefix = body.strip_suffix(part)?;
    let suffix = part.strip_prefix(word)?;
    let length = part.encode_utf16().count() + 1;
    if !from_ru && matches!(word, "b" | "d" | "jn") {
        let hint = recent(prefix);
        if hint.starts_with("rr")
            || hint == "err"
            || word == "jn" && (hint.is_empty() || hint.starts_with('r'))
        {
            let short: String = word
                .chars()
                .map(keyboard::mapper(false, false, false))
                .collect();
            return Some((length, format!("{short}{suffix}{end}")));
        }
        return None;
    }
    let head = if from_ru {
        None
    } else {
        preceding_initial(prefix)
    };
    // A final QWERTY punctuation key can be part of a word (e.g. Ж or Б).
    let extended = if !from_ru && suffix.starts_with(['.', ',', ':', ';']) {
        token(&part[..word.len() + 1], false, head, known).map(|s| (s, &suffix[1..]))
    } else {
        None
    };
    let (mapped, marks) =
        extended.or_else(|| token(word, from_ru, head, known).map(|s| (s, suffix)))?;
    if let Some(initial) = head {
        let left = keyboard::mapper(false, false, false)(initial.chars().next()?);
        let gap = prefix.chars().next_back()?;
        Some((length + 2, format!("{left}{gap}{mapped}{marks}{end}")))
    } else {
        Some((length, format!("{mapped}{marks}{end}")))
    }
}

/// Return the width of the replacement suffix in UTF-16, including the final space.
/// On refusal return zero and leave the entire input untouched.
///
/// # Safety
/// The caller grants exclusive access to count initialized UTF-16 units. The optional
/// synchronous dictionary must read the NUL-terminated word only during the call.
/// It returns 1 for a match, 0 for an unknown word or -1 for an unavailable dictionary.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn rya_auto_utf16(
    text: *mut u16,
    count: usize,
    from_ru: i32,
    known: Option<Known>,
) -> usize {
    if text.is_null()
        || !text.is_aligned()
        || !(1..=256).contains(&count)
        || !matches!(from_ru, 0 | 1)
    {
        return 0;
    }
    // SAFETY: count is bounded and the caller grants exclusive access.
    let units = unsafe { std::slice::from_raw_parts_mut(text, count) };
    if !matches!(units.last(), Some(32 | 0xa0)) || units.iter().any(|&u| u < 32 && u != 9) {
        return 0;
    }
    let Ok(line) = String::from_utf16(units) else {
        return 0;
    };
    let lookup = |word: &str, ru: bool| {
        let callback = known?;
        let terminated: Vec<_> = word.encode_utf16().chain([0]).collect();
        // SAFETY: the terminated word lives for this synchronous lookup.
        match unsafe { callback(terminated.as_ptr(), i32::from(ru)) } {
            0 => Some(false),
            1 => Some(true),
            _ => None,
        }
    };
    let Some((width, result)) = decide(&line, from_ru != 0, &lookup) else {
        return 0;
    };
    if width > count || result.encode_utf16().count() != width {
        return 0;
    }
    for (unit, replacement) in units[count - width..].iter_mut().zip(result.encode_utf16()) {
        *unit = replacement;
    }
    width
}

#[cfg(test)]
mod tests {
    use super::*;

    fn apply(line: &str, from_ru: bool, known: Option<Known>) -> (String, usize) {
        let mut units: Vec<_> = line.encode_utf16().collect();
        let count = units.len();
        units.push(0xFFFF);
        // SAFETY: only the initialized input, excluding the guard, is borrowed.
        let width = unsafe { rya_auto_utf16(units.as_mut_ptr(), count, i32::from(from_ru), known) };
        assert_eq!(units.pop(), Some(0xFFFF));
        (String::from_utf16(&units).unwrap(), width)
    }

    unsafe extern "C" fn missing(_: *const u16, _: i32) -> i32 {
        -1
    }

    #[test]
    fn offline_fallback_only_changes_the_completed_suffix() {
        for (src, from_ru, expected) in [
            ("ghbdtn ", false, "привет "),
            ("Ghbdtn, ", false, "Привет, "),
            ("руддщ ", true, "hello "),
            ("Кгые ", true, "Rust "),
            ("щзутсщву ", true, "opencode "),
            ("вуузыуул ", true, "deepseek "),
            ("nhfrnjh ", false, "трактор "),
            ("[kt,! ", false, "хлеб! "),
            ("lj;lm, ", false, "дождь, "),
            ("Djhjyt; ", false, "Воронеж "),
        ] {
            for known in [None, Some(missing as Known)] {
                let line = format!("🙂 before {src}");
                let (actual, width) = apply(&line, from_ru, known);
                assert_eq!(actual, format!("🙂 before {expected}"));
                assert_eq!(width, src.encode_utf16().count());
            }
        }
    }

    #[test]
    fn context_can_extend_a_single_replacement_to_the_initial() {
        for (line, expected, width) in [
            ("f nen ", "а тут ", 6),
            ("d nhtt ", "в трее ", 7),
            ("b rfr ", "и как ", 6),
            ("вот f nfv, ", "вот а там, ", 7),
            ("d yfxfkt ", "в начале ", 9),
            ("я работаю в codex b ", "я работаю в codex и ", 2),
        ] {
            assert_eq!(apply(line, false, None), (expected.into(), width));
        }
    }

    #[test]
    fn composer_preserves_spaces_between_words_and_after_the_suffix() {
        for gap in [' ', '\u{a0}'] {
            for end in [' ', '\u{a0}'] {
                let input = format!("вот f{gap}nen{end}");
                assert_eq!(
                    apply(&input, false, None),
                    (format!("вот а{gap}тут{end}"), 6)
                );
                let input = format!("🗒️ руддщ!{end}");
                assert_eq!(apply(&input, true, None), (format!("🗒️ hello!{end}"), 7));
            }
        }
        for text in ["ghbdtn\u{200b}", "f\u{a0}test ", "b\u{a0}", "ghbdtn\u{a0} "] {
            assert_eq!(apply(text, false, None), (text.into(), 0));
        }
    }

    #[test]
    fn abstains_on_boundaries_identifiers_and_mixed_tokens() {
        for text in [
            "",
            " ",
            "ghbdtn",
            "ghbdtn  ",
            "ghbdtn\t",
            "x\nghbdtn ",
            "a\0ghbdtn ",
            "теsт ",
            "her ",
            "рук ",
            "Чай ",
            "сфе ",
            "GhBdtn ",
            "кГые ",
            "КГЫЕ ",
            "https://ghbdtn.org ",
            "кгые.rs ",
            "ghbdtn_1 ",
            "a@ghbdtn.org ",
            "rust ",
            "hello ",
            "привет ",
            "b ",
            "d ",
            "f ",
            "nen ",
            "f test ",
            "git f nen ",
            "диск d ",
            "я пишу class b ",
            "план b ",
        ] {
            for ru in [false, true] {
                assert_eq!(apply(text, ru, None), (text.into(), 0));
            }
        }
        let long = "x".repeat(249) + " ghbdtn ";
        assert_eq!(apply(&long, false, None), (long, 0));
        let mut bad = [0xD800, 32];
        // SAFETY: both elements are initialized and exclusively borrowed.
        unsafe {
            assert_eq!(rya_auto_utf16(bad.as_mut_ptr(), bad.len(), 0, None), 0);
        }
        assert_eq!(bad, [0xD800, 32]);
    }

    #[test]
    fn fragment_accepted_by_windows_is_not_the_whole_word() {
        let partial = |_: &str, ru: bool| (!ru).then_some(true);
        assert_eq!(decide("[kt, ", false, &partial), Some((5, "хлеб ".into())));
        for text in ["kt ", "kt, ", "[kt ", "[kt] ", "[test, ", "ghbdtn, "] {
            assert_eq!(decide(text, false, &partial), None, "{text}");
        }
        let rejected = |_: &str, ru: bool| Some(!ru);
        assert_eq!(decide("[kt, ", false, &rejected), None);
    }

    #[test]
    fn dictionaries_extend_the_vocabulary_and_protect_known_originals() {
        unsafe extern "C" fn dictionary(p: *const u16, ru: i32) -> i32 {
            // SAFETY: the callback receives a terminated word from the adapter.
            let mut n = 0;
            while unsafe { *p.add(n) } != 0 {
                n += 1;
            }
            let word = String::from_utf16_lossy(unsafe { std::slice::from_raw_parts(p, n) });
            i32::from(matches!(
                (word.as_str(), ru),
                ("карандаш" | "кгые", 1) | ("ghbdtn", 0)
            ))
        }
        let known = Some(dictionary as Known);
        assert_eq!(apply("rfhfylfi ", false, known), ("карандаш ".into(), 9));
        for (text, ru) in [("ghbdtn, ", false), ("кгые ", true), ("руддщ ", true)] {
            assert_eq!(apply(text, ru, known), (text.into(), 0));
        }
        assert_eq!(apply("rfhfylfi ", false, None), ("rfhfylfi ".into(), 0));
    }
}
