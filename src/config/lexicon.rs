//! Personal dictionary. Store only the spelling, indexed in the correct
//! language. Keyboard variants are applied at input time.
use super::Config;

pub(super) fn language(word: &str) -> Option<&'static str> {
    if !(3..=48).contains(&word.chars().count()) {
        return None;
    }
    if word.bytes().all(|c| c.is_ascii_lowercase()) {
        Some("EN")
    } else if word.chars().all(|c| matches!(c, 'а'..='я' | 'ё')) {
        Some("RU")
    } else {
        None
    }
}

pub fn personal_word(input: &str) -> Result<(String, &'static str), String> {
    let word = input.trim().to_lowercase();
    let lang = language(&word).ok_or("Введите одно слово из 3–48 русских или английских букв.")?;
    Ok((word, lang))
}

pub(super) fn feedback(cfg: &Config, word: &str, lang: &str) -> String {
    use crate::actions::preview;
    if !cfg.enabled("auto") {
        return format!("«{word}» сохранено. Автоисправление выключено.");
    }
    let (keys, source) = preview(cfg, word, lang, true);
    if preview(cfg, &keys, &source, false).0 == word {
        format!("В словарь добавлено «{word}». Набор в другой раскладке — {keys}.")
    } else {
        format!("«{word}» сохранено. Для замены «{keys}» проверьте правило switch.")
    }
}

impl Config {
    pub(crate) fn learned(&self, word: &str) -> bool {
        self.lists.get("words").is_some_and(|words| {
            words.contains_key(word)
                || (word.chars().any(char::is_uppercase)
                    && words.contains_key(&word.to_lowercase()))
        })
    }
}
