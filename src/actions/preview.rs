//! Shared text decisions for the editor, CLI and settings. The caller supplies all input.
use crate::config::Config;

mod phrase;
mod recognition;
pub(crate) use phrase::{leading_pair, wait_for_more};

// Physical keys from the number row through the bottom row, unshifted then shifted.
const US: &str = concat!(
    "`1234567890-=qwertyuiop[]\\asdfghjkl;'zxcvbnm,./",
    "~!@#$%^&*()_+QWERTYUIOP{}|ASDFGHJKL:\"ZXCVBNM<>?"
);
const GB: &str = concat!(
    "`1234567890-=qwertyuiop[]#asdfghjkl;'zxcvbnm,./",
    "¬!\"£$%^&*()_+QWERTYUIOP{}~ASDFGHJKL:@ZXCVBNM<>?"
);
const RU: &str = concat!(
    "ё1234567890-=йцукенгшщзхъ\\фывапролджэячсмитьбю.",
    "Ё!\"№;%:?*()_+ЙЦУКЕНГШЩЗХЪ/ФЫВАПРОЛДЖЭЯЧСМИТЬБЮ,"
);
const RU_MAC: &str = concat!(
    "<1234567890-=йцукенгшщзхъёфывапролджэячсмитьбю/",
    ">!\"№%:,.;()_+ЙЦУКЕНГШЩЗХЪЁФЫВАПРОЛДЖЭЯЧСМИТЬБЮ?"
);

// Build each layout/direction once. Do not scan both keyboard rows again
// for every letter of every word. Unknown Unicode scalars pass through.
fn convert(cfg: &Config, input: &str, from: &str) -> String {
    use std::sync::OnceLock;
    fn slot(ch: char) -> Option<usize> {
        match ch {
            '\0'..='\u{7f}' => Some(ch as usize),
            'Ё'..='ё' => Some(128 + ch as usize - 'Ё' as usize),
            '£' => Some(209),
            '¬' => Some(210),
            '№' => Some(211),
            _ => None,
        }
    }
    static MAPS: [OnceLock<[char; 212]>; 8] = [const { OnceLock::new() }; 8];
    let mac = cfg.get("layout-ru") == "ru_mac";
    let gb = cfg.get("layout-en") == "gb";
    let reverse = from == "RU";
    let index = 4 * usize::from(mac) + 2 * usize::from(gb) + usize::from(reverse);
    let map = MAPS[index].get_or_init(|| {
        let ru = if mac { RU_MAC } else { RU };
        let en = if gb { GB } else { US };
        let (src, dst) = if reverse { (ru, en) } else { (en, ru) };
        let mut table = ['\0'; 212];
        for (key, value) in src.chars().zip(dst.chars()) {
            table[slot(key).expect("physical keyboard key")] = value;
        }
        table
    });
    input
        .chars()
        .map(|ch| {
            slot(ch)
                .map(|i| map[i])
                .filter(|v| *v != '\0')
                .unwrap_or(ch)
        })
        .collect()
}

fn direction(text: &str, fallback: &str) -> &'static str {
    match text
        .chars()
        .find(|c| c.is_ascii_alphabetic() || matches!(c, 'А'..='я' | 'Ё' | 'ё'))
    {
        Some(c) if c.is_ascii() => "EN",
        Some(_) => "RU",
        None if fallback == "RU" => "RU",
        _ => "EN",
    }
}

fn other(layout: &str) -> &'static str {
    if layout == "RU" { "EN" } else { "RU" }
}

fn normalize_case(cfg: &Config, word: &str) -> String {
    let mut chars = word.chars();
    let (Some(a), Some(b), Some(c)) = (chars.next(), chars.next(), chars.next()) else {
        return word.to_owned();
    };
    if cfg.enabled("double-caps")
        && a.is_uppercase()
        && b.is_uppercase()
        && c.is_lowercase()
        && !chars.as_str().is_empty()
        && chars.clone().all(char::is_lowercase)
    {
        return format!("{a}{}{c}{}", b.to_lowercase(), chars.as_str());
    }
    if cfg.enabled("caps-lock")
        && a.is_lowercase()
        && b.is_uppercase()
        && c.is_uppercase()
        && chars.clone().all(char::is_uppercase)
    {
        return format!(
            "{}{}{}{}",
            a.to_uppercase(),
            b.to_lowercase(),
            c.to_lowercase(),
            chars.as_str().to_lowercase()
        );
    }
    word.to_owned()
}

fn entry<'a>(cfg: &'a Config, list: &str, word: &str) -> Option<&'a str> {
    let entries = cfg.lists.get(list)?;
    entries
        .get(word)
        .or_else(|| entries.get(&word.to_lowercase()))
        .map(String::as_str)
}

pub fn warm_up() {
    recognition::warm_up();
}

pub const CURSOR: &str = "{cursor}";

/// Offsets in GtkTextBuffer are Unicode scalar positions, not UTF-8 bytes.
pub fn template(value: &str) -> (String, Option<i32>) {
    if let Some((head, tail)) = value.split_once(CURSOR)
        && !tail.contains(CURSOR)
        && (!head.is_empty() || !tail.is_empty())
    {
        return (format!("{head}{tail}"), Some(head.chars().count() as i32));
    }
    (value.to_owned(), None)
}

pub fn expansion_cursor(cfg: &Config, part: &str, layout: &str) -> Option<i32> {
    let word = part.trim_end_matches(['!', '?', '.', ',', ':', ';']);
    let value = entry(cfg, "expansions", word).or_else(|| {
        entry(
            cfg,
            "expansions",
            &convert(cfg, word, direction(word, layout)),
        )
    })?;
    template(value).1
}

pub fn expansion(cfg: &Config, part: &str, layout: &str) -> bool {
    if !cfg.enabled("expand") || !cfg.lists.contains_key("expansions") {
        return false;
    }
    let word = part.trim_end_matches(['!', '?', '.', ',', ':', ';']);
    cfg.rule(word) != Some("keep")
        && (entry(cfg, "expansions", word).is_some()
            || entry(
                cfg,
                "expansions",
                &convert(cfg, word, direction(word, layout)),
            )
            .is_some())
}

// A tiny script hint, never a copy of the preceding words. The IBus front end
// uses the same three markers when the client offers only preedit.
pub(crate) fn recent_scripts(prefix: &str) -> String {
    let mut recent = String::new();
    for token in prefix.split_whitespace().rev().take(3) {
        let word = token.trim_end_matches(['!', '?', '.', ',', ':', ';']);
        recent.insert(
            0,
            if matches!(
                word.to_lowercase().as_str(),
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
                    | "витамин"
            ) {
                'x'
            } else if !word.is_empty() && word.chars().all(russian) {
                'r'
            } else if word.len() >= 5 && word.bytes().all(|c| c.is_ascii_alphabetic()) {
                'e'
            } else {
                'x'
            },
        );
    }
    recent
}

fn russian(c: char) -> bool {
    matches!(c, 'А'..='я' | 'ё' | 'Ё')
}

fn short_russian(word: &str, recent: &str) -> bool {
    // One Latin product name inside Russian prose is common. A lone 'b'
    // is also a valid English letter, so require two Russian words.
    match word {
        "b" | "d" => recent.ends_with("rr") || recent == "rre",
        "jn" => recent.is_empty() || recent.ends_with('r') || recent == "rre",
        _ => false,
    }
}

/// Reversible delimiters around a short Russian phrase. Keep the inner text
/// and any sentence punctuation verbatim, without a keyboard layout change.
pub(crate) fn paired_quotes(part: &str, undo: bool) -> Option<String> {
    let word = part.trim_end_matches(['!', '?', '.', ',', ':', ';']);
    for (a, b, c, d) in [("Э", "Э", "\"", "\""), ("ББ", "ЮЮ", "«", "»")] {
        let (open, close, left, right) = if undo { (c, d, a, b) } else { (a, b, c, d) };
        if let Some(inner) = word.strip_prefix(open).and_then(|s| s.strip_suffix(close))
            && phrase::valid_body(inner)
            && (!inner.contains(' ') || undo || phrase::quote_start(word))
        {
            return Some(format!("{left}{inner}{right}{}", &part[word.len()..]));
        }
    }
    None
}

fn token(cfg: &Config, part: &str, layout: &mut &'static str, recent: &str) -> String {
    let word = part.trim_end_matches(['!', '?', '.', ',', ':', ';']);
    let suffix = &part[word.len()..];
    let source = direction(word, layout);
    // A final QWERTY key can be part of the word: Djhjyt; is Воронеж,
    // even though Вороне is also valid. Consult the complete token first.
    let candidate = suffix
        .chars()
        .next()
        .filter(|ch| source == "EN" && matches!(ch, '.' | ',' | ':' | ';'))
        .map(|ch| &part[..word.len() + ch.len_utf8()]);
    if let Some(full) = candidate {
        match cfg.rule(full) {
            Some("keep") => return part.to_owned(),
            Some("switch") if cfg.enabled("auto") => {
                *layout = other(source);
                return normalize_case(cfg, &convert(cfg, full, source)) + &part[full.len()..];
            }
            _ => {}
        }
    }
    let rule = cfg.rule(word);
    if rule == Some("keep") {
        return part.to_owned();
    }
    let converted = convert(cfg, word, source);
    if cfg.enabled("expand") {
        if let Some(text) = entry(cfg, "expansions", word) {
            return template(text).0 + suffix;
        }
        if let Some(text) = entry(cfg, "expansions", &converted) {
            *layout = other(source);
            return template(text).0 + suffix;
        }
    }
    if cfg.enabled("auto") {
        if rule.is_none() {
            if cfg.get("layout-en") == "us"
                && let Some(quoted) = paired_quotes(part, false)
            {
                return quoted;
            }
            if short_russian(word, recent) {
                *layout = "RU";
                return converted + suffix;
            }
        }
        if rule.is_none()
            && let Some(full) = candidate
        {
            let extended = convert(cfg, full, source);
            if recognition::accepts(cfg, full, &extended, source) {
                *layout = other(source);
                return normalize_case(cfg, &extended) + &part[full.len()..];
            }
        }
        if rule == Some("switch") || recognition::accepts(cfg, word, &converted, source) {
            *layout = other(source);
            return normalize_case(cfg, &converted) + suffix;
        }
    }
    normalize_case(cfg, word) + suffix
}

/// Return the text and simulated next layout. The caller handles pause and application exclusions.
pub fn preview(cfg: &Config, input: &str, layout: &str, force: bool) -> (String, String) {
    preview_with_context(cfg, input, layout, force, "")
}

pub(crate) fn preview_with_context(
    cfg: &Config,
    input: &str,
    layout: &str,
    force: bool,
    recent: &str,
) -> (String, String) {
    let mut next = if layout == "RU" { "RU" } else { "EN" };
    if force {
        let source = direction(input, next);
        let converted = convert(cfg, input, source);
        if converted != input {
            next = other(source)
        }
        return (converted, next.into());
    }
    let mut result = String::with_capacity(input.len());
    let mut rest = input;
    while !rest.is_empty() {
        let (mut part, mut tail) =
            rest.split_at(rest.find(char::is_whitespace).unwrap_or(rest.len()));
        if cfg.enabled("auto")
            && tail.starts_with(' ')
            && let Some(n) = phrase::quoted_len(cfg, part, tail)
        {
            (part, tail) = rest.split_at(n);
        }
        let spaces = tail.trim_start();
        let separator = &tail[..tail.len() - spaces.len()];
        if !part.is_empty() {
            let context;
            let hint = if !result.is_empty()
                && matches!(
                    part.trim_end_matches(['!', '?', '.', ',', ':', ';']),
                    "b" | "d" | "f" | "jn"
                ) {
                context = format!("{recent}{}", recent_scripts(&result));
                &context[context.len().saturating_sub(3)..]
            } else {
                recent
            };
            if matches!(part, "b" | "d" | "f")
                && separator == " "
                && let Some(after) = spaces.split_whitespace().next()
                && let Some(pair) = leading_pair(cfg, part, after, hint)
            {
                result.push_str(&pair);
                next = "RU";
                rest = &spaces[after.len()..];
                continue;
            }
            result.push_str(&token(cfg, part, &mut next, hint));
        }
        if separator == "  " && cfg.enabled("double-space") && part.ends_with(char::is_alphabetic) {
            result.push_str(", ");
        } else {
            result.push_str(separator);
        }
        rest = spaces;
    }
    (result, next.into())
}

#[cfg(test)]
mod tests {
    use super::*;
    fn config() -> Config {
        let mut cfg = Config::default();
        for name in ["auto", "expand", "double-caps", "caps-lock", "double-space"] {
            cfg.options.insert(name.into(), "true".into());
        }
        cfg
    }

    #[test]
    fn converts_physical_keys_and_preserves_non_keyboard_characters() {
        let mut cfg = config();
        assert_eq!(convert(&cfg, "Ghbdtn? vbh! 🙂", "EN"), "Привет, мир! 🙂");
        assert_eq!(convert(&cfg, "Ёжик", "RU"), "~;br");
        for (en_key, en) in [("us", US), ("gb", GB)] {
            cfg.options.insert("layout-en".into(), en_key.into());
            for (ru_key, ru) in [("ru", RU), ("ru_mac", RU_MAC)] {
                cfg.options.insert("layout-ru".into(), ru_key.into());
                assert_eq!(convert(&cfg, en, "EN"), ru);
                assert_eq!(convert(&cfg, ru, "RU"), en);
                assert_eq!(convert(&cfg, "🙂Ї\t\nі", "RU"), "🙂Ї\t\nі");
            }
        }
        assert_eq!(convert(&cfg, "£#@^", "EN"), "№ёЭ,");
    }

    #[test]
    fn handles_both_directions_without_touching_ambiguous_words() {
        let cfg = config();
        for (text, source, want, layout) in [
            ("ghbdtn", "EN", "привет", "RU"),
            ("руддщ ", "RU", "hello ", "EN"),
            (" Ghbdtn, vbh!\n", "EN", " Привет, мир!\n", "RU"),
            ("пщщв ьщктштп", "RU", "good morning", "EN"),
            ("her", "EN", "her", "EN"),
            ("рук", "RU", "рук", "RU"),
            (
                "ghbdtn.com https://ghbdtn.org",
                "EN",
                "ghbdtn.com https://ghbdtn.org",
                "EN",
            ),
        ] {
            assert_eq!(
                preview(&cfg, text, source, false),
                (want.into(), layout.into()),
                "{text}"
            );
        }
    }

    #[test]
    fn manual_mode_and_explicit_rules() {
        let mut cfg = config();
        let rules = cfg.lists.entry("rules".into()).or_default();
        rules.insert("ghbdtn".into(), "keep".into());
        rules.insert("her".into(), "switch".into());
        assert_eq!(preview(&cfg, "ghbdtn", "EN", false).0, "ghbdtn");
        assert_eq!(preview(&cfg, "her", "EN", false).0, "рук");
        cfg.options.insert("auto".into(), "false".into());
        assert_eq!(preview(&cfg, "her", "EN", false).0, "her");
        assert_eq!(preview(&cfg, "руддщ", "RU", false).0, "руддщ");
        assert_eq!(
            preview(&cfg, "ghbdtn", "EN", true),
            ("привет".into(), "RU".into())
        );
    }

    #[test]
    fn complete_letter_key_rules_override_shorter_prefixes() {
        let mut cfg = config();
        for (prefix, full, want) in [("keep", "switch", "хлеб!"), ("switch", "keep", "[kt,!")] {
            let rules = cfg.lists.entry("rules".into()).or_default();
            rules.insert("prefix:[kt".into(), prefix.into());
            rules.insert("[kt,".into(), full.into());
            assert_eq!(preview(&cfg, "[kt,!", "EN", false).0, want);
        }
    }

    #[test]
    fn dictionary_decisions_include_the_next_layout_and_preserve_separators() {
        let cfg = Config::default();
        for (input, initial, text, next) in [
            ("nhfrnjh ", "EN", "трактор ", "RU"),
            ("Зшфтщ!\n", "RU", "Piano!\n", "EN"),
            ("[kt,!", "EN", "хлеб!", "RU"),
            ("Ырудеук.", "RU", "Shelter.", "EN"),
            ("lj;lm, ", "EN", "дождь, ", "RU"),
            ("Djhjyt; ", "EN", "Воронеж ", "RU"),
            ("Gfhb;! ", "EN", "Париж! ", "RU"),
            ("ghbdtn, ", "EN", "привет, ", "RU"),
        ] {
            assert_eq!(
                preview(&cfg, input, initial, false),
                (text.into(), next.into()),
                "{input}"
            );
        }
    }

    #[test]
    fn refuses_ambiguous_mixed_and_structured_tokens_without_switching() {
        let cfg = Config::default();
        for (input, initial) in [
            ("her", "EN"),
            ("рук", "RU"),
            ("an", "EN"),
            ("да", "RU"),
            ("Chicago", "EN"),
            ("gelt", "EN"),
            ("kerb", "EN"),
            ("Ульяновск", "RU"),
            ("nhfrnjh.jsx", "EN"),
            ("--nhfrnjh", "EN"),
            ("a@nhfrnjh.org", "EN"),
            ("git status", "EN"),
            ("https://nhfrnjh.test/зшфтщ", "RU"),
            ("let nhfrnjh_1=42;", "EN"),
            ("Зшфnщ", "RU"),
            ("Теsт", "RU"),
            ("\"nhfrnjh\"", "EN"),
            ("99,05%", "RU"),
            ("NHFR", "EN"),
        ] {
            assert_eq!(
                preview(&cfg, input, initial, false),
                (input.into(), initial.into()),
                "{input}"
            );
        }
    }

    #[test]
    fn template_preserves_unicode_offsets_and_never_expands_input_as_a_command() {
        let mut cfg = config();
        cfg.lists
            .entry("expansions".into())
            .or_default()
            .insert("тст".into(), "🙂 Ответ ({cursor})".into());
        for token in ["тст", "ncn"] {
            assert_eq!(preview(&cfg, token, "EN", false).0, "🙂 Ответ ()");
            assert_eq!(expansion_cursor(&cfg, token, "EN"), Some(9));
        }
        assert_eq!(preview(&cfg, "{cursor}", "EN", false).0, "{cursor}");
    }

    #[test]
    fn expansions_are_not_recursive_and_typo_switches_are_independent() {
        let mut cfg = config();
        let list = cfg.lists.entry("expansions".into()).or_default();
        list.insert("тст".into(), "тест".into());
        list.insert("тест".into(), "повтор".into());
        assert_eq!(preview(&cfg, "тст ncn", "EN", false).0, "тест тест");
        assert_eq!(
            preview(&cfg, "ПРивет  пРИВЕТ СПб", "RU", false).0,
            "Привет, Привет СПб"
        );
        for name in ["expand", "double-caps", "caps-lock", "double-space"] {
            cfg.options.insert(name.into(), "false".into());
        }
        let text = "тст  ПРивет пРИВЕТ";
        assert_eq!(preview(&cfg, text, "RU", false).0, text);
    }
}

#[cfg(test)]
mod short_input {
    use super::*;
    #[test]
    fn short_tech_names_and_initial_a() {
        let mut cfg = Config::default();
        for (src, dst) in [
            ("кгые", "rust"),
            ("Кгые", "Rust"),
            ("кгые быстрый.", "rust быстрый."),
            ("f nen оно работает?", "а тут оно работает?"),
            ("f nen,", "а тут,"),
            ("b nen", "и тут"),
            ("f nfv", "а там"),
            ("f как", "а как"),
            ("f rfr", "а как"),
        ] {
            assert_eq!(preview(&cfg, src, "EN", false).0, dst, "{src}");
        }
        for src in [
            "f",
            "F",
            "nen",
            "f test",
            "function f nen",
            "функция f тут",
            "кнопка f тут",
            "git f nen",
            "ctrl f тут",
            "f = 42",
            "f nen.py",
            "кгые.rs",
            "КГЫЕ",
            "кГые",
            "кгые42",
            "rust",
            "Rust",
            "Чай",
            "сфе",
        ] {
            assert_eq!(preview(&cfg, src, "RU", false).0, src, "{src}");
        }
        for word in ["кгые", "nen"] {
            cfg.lists
                .entry("rules".into())
                .or_default()
                .insert(word.into(), "keep".into());
        }
        assert_eq!(preview(&cfg, "кгые", "RU", false).0, "кгые");
        assert_eq!(preview(&cfg, "f nen", "EN", false).0, "f nen");
        cfg.lists
            .get_mut("rules")
            .unwrap()
            .insert("nen".into(), "switch".into());
        assert_eq!(preview(&cfg, "f nen", "EN", false).0, "а тут");
        cfg.lists
            .entry("expansions".into())
            .or_default()
            .insert("nen".into(), "сокращение".into());
        assert_eq!(preview(&cfg, "f nen", "EN", false).0, "f сокращение");
        cfg.lists.remove("expansions");
        cfg.options.insert("auto".into(), "false".into());
        assert_eq!(preview(&cfg, "f nen", "EN", false).0, "f nen");
    }

    #[test]
    fn explicit_dictionary_words_stay_local_and_reversible() {
        let mut cfg = Config::default();
        assert_eq!(preview(&cfg, "яшп", "RU", false).0, "яшп");
        cfg.lists.entry("words".into()).or_default().extend([
            ("zig".into(), "EN".into()),
            ("тут".into(), "RU".into()),
            ("рук".into(), "RU".into()),
        ]);
        for (src, dst) in [
            ("яшп", "zig"),
            ("Яшп", "Zig"),
            ("nen", "тут"),
            ("zig", "zig"),
            ("her", "her"),
            ("яшп.test", "яшп.test"),
            ("яшп42", "яшп42"),
            ("яШп", "яШп"),
        ] {
            assert_eq!(preview(&cfg, src, "RU", false).0, dst, "{src}");
        }
        cfg.lists
            .entry("rules".into())
            .or_default()
            .insert("яшп".into(), "keep".into());
        assert_eq!(preview(&cfg, "яшп", "RU", false).0, "яшп");
        cfg.options.insert("auto".into(), "false".into());
        assert_eq!(preview(&cfg, "nen", "EN", false).0, "nen");
    }

    #[test]
    fn leading_letters_wait_for_evidence_to_the_right() {
        let mut cfg = Config::default();
        for (src, dst) in [
            ("b rfr ", "и как "),
            ("b jyj ", "и оно "),
            ("d rjltrct ", "в кодексе "),
            (
                "b как это сейчас работает? b оно точно работает?",
                "и как это сейчас работает? и оно точно работает?",
            ),
            ("d начале", "в начале"),
        ] {
            assert_eq!(preview(&cfg, src, "EN", false).0, dst, "{src}");
        }
        for src in [
            "b",
            "d",
            "b test",
            "d drive",
            "plan b как",
            "a + b как",
            "git b как",
            "диск d называется",
            "b = 10",
            "d file.txt",
            "B как",
            "d как_дела",
        ] {
            assert_eq!(preview(&cfg, src, "EN", false).0, src, "{src}");
        }
        cfg.lists
            .entry("rules".into())
            .or_default()
            .insert("b".into(), "keep".into());
        assert_eq!(preview(&cfg, "b как", "EN", false).0, "b как");
    }

    #[test]
    fn paired_quotes_can_enclose_a_short_phrase() {
        let mut cfg = Config::default();
        for (src, dst) in [
            ("Эя напишу в кавычкахЭ", "\"я напишу в кавычках\""),
            ("тут Эдва словаЭ.", "тут \"два слова\"."),
            ("Эдва словаЭ\nтекст", "\"два слова\"\nтекст"),
            ("ББПривет мирЮЮ!", "«Привет мир»!"),
        ] {
            assert_eq!(
                preview(&cfg, src, "RU", false),
                (dst.into(), "RU".into()),
                "{src}"
            );
        }
        for src in [
            "Это пример",
            "Эя напишу",
            "Эя  пишуЭ",
            "Эя\nпишуЭ",
            "Эя тут\u{2003}пишуЭ",
            "Эраз два три четыре пять шесть семь восемь девятьЭ",
            "Эя тутЮЮ",
            "Эфайл /путьЭ",
        ] {
            assert_eq!(preview(&cfg, src, "RU", false).0, src, "{src}");
        }
        cfg.options.insert("auto".into(), "false".into());
        assert_eq!(preview(&cfg, "Эдва словаЭ", "RU", false).0, "Эдва словаЭ");
    }

    #[test]
    fn short_russian_words_need_a_safe_context() {
        let mut cfg = Config::default();
        for (src, dst) in [
            ("я работаю в codex b ", "я работаю в codex и "),
            ("пишу по русски b ", "пишу по русски и "),
            ("jn этого", "от этого"),
            ("мне грустно jn этого", "мне грустно от этого"),
        ] {
            assert_eq!(preview(&cfg, src, "EN", false), (dst.into(), "RU".into()));
        }
        for src in [
            "b",
            "B",
            "plan b",
            "я выбрал plan b",
            "это план b",
            "тут команда git b",
            "я пишу class b",
            "a + b",
            "я пишу a b",
            "я пишу x + b",
            "я пишу hello world b",
            "class jn",
            "JN",
            "git b",
            "файл.jn",
            "jn_1",
        ] {
            assert_eq!(
                preview(&cfg, src, "EN", false),
                (src.into(), "EN".into()),
                "{src}"
            );
        }
        cfg.lists
            .entry("rules".into())
            .or_default()
            .insert("b".into(), "keep".into());
        assert_eq!(
            preview(&cfg, "я работаю в codex b", "EN", false).0,
            "я работаю в codex b"
        );
        cfg.options.insert("auto".into(), "false".into());
        assert_eq!(preview(&cfg, "jn", "EN", false).0, "jn");
    }

    #[test]
    fn paired_quotes_keep_layout_and_sentence_punctuation() {
        let mut cfg = Config::default();
        for (src, dst) in [
            ("ЭотЭ", "\"от\""),
            ("ББсловоЮЮ,", "«слово»,"),
            ("ЭПриветЭ!", "\"Привет\"!"),
            ("ЭиЭ ", "\"и\" "),
        ] {
            assert_eq!(preview(&cfg, src, "RU", false), (dst.into(), "RU".into()));
        }
        for src in [
            "Э",
            "ЭЭ",
            "Эхо",
            "ЭТОЭ",
            "Эстония",
            "ЭэЭ",
            "эотэ",
            "БЮ",
            "ББЮЮ",
            "ББотЮ",
            "ЭотЭто",
            "Эмой.файлЭ",
            "путь/ЭотЭ",
            "Эот_доЭ",
        ] {
            assert_eq!(preview(&cfg, src, "RU", false).0, src, "{src}");
        }
        cfg.lists
            .entry("rules".into())
            .or_default()
            .insert("ЭотЭ".into(), "keep".into());
        assert_eq!(preview(&cfg, "ЭотЭ", "RU", false).0, "ЭотЭ");
        cfg.options.insert("auto".into(), "false".into());
        assert_eq!(preview(&cfg, "ЭсловоЭ", "RU", false).0, "ЭсловоЭ");
    }

    #[test]
    fn short_ambiguous_shape_stays_manual() {
        let cfg = Config::default();
        for (text, layout) in [("сфе ", "RU"), ("рук ", "RU"), ("her ", "EN")] {
            assert_eq!(
                preview(&cfg, text, layout, false),
                (text.to_string(), layout.into())
            );
        }
        assert_eq!(
            preview(&cfg, "сфе", "RU", true),
            ("cat".into(), "EN".into())
        );
        let mut cfg = cfg;
        cfg.lists
            .entry("rules".into())
            .or_default()
            .insert("сфе".into(), "switch".into());
        assert_eq!(
            preview(&cfg, "сфе ", "RU", false),
            ("cat ".into(), "EN".into())
        );
    }
}
