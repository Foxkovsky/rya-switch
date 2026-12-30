//! Shared text decisions for the editor, CLI and settings. The caller supplies all input.
use crate::config::Config;

mod recognition;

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

fn convert(cfg: &Config, input: &str, from: &str) -> String {
    let ru = if cfg.get("layout-ru") == "ru_mac" {
        RU_MAC
    } else {
        RU
    };
    let en = if cfg.get("layout-en") == "gb" { GB } else { US };
    let (src, dst) = if from == "RU" { (ru, en) } else { (en, ru) };
    input
        .chars()
        .map(|ch| {
            src.chars()
                .zip(dst.chars())
                .find_map(|(a, b)| (ch == a).then_some(b))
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

fn token(cfg: &Config, part: &str, layout: &mut &'static str) -> String {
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
        if rule.is_none()
            && let Some(full) = candidate
        {
            let extended = convert(cfg, full, source);
            if recognition::accepts(full, &extended, source) {
                *layout = other(source);
                return normalize_case(cfg, &extended) + &part[full.len()..];
            }
        }
        if rule == Some("switch") || recognition::accepts(word, &converted, source) {
            *layout = other(source);
            return normalize_case(cfg, &converted) + suffix;
        }
    }
    normalize_case(cfg, word) + suffix
}

/// Return the text and simulated next layout. The caller handles pause and application exclusions.
pub fn preview(cfg: &Config, input: &str, layout: &str, force: bool) -> (String, String) {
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
        let (part, tail) = rest.split_at(rest.find(char::is_whitespace).unwrap_or(rest.len()));
        let spaces = tail.trim_start();
        let separator = &tail[..tail.len() - spaces.len()];
        if !part.is_empty() {
            result.push_str(&token(cfg, part, &mut next));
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
