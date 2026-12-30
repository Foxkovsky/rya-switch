//! Shared settings for the command line, the tray and the preferences window.
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;

mod lexicon;
mod shortcuts;
mod store;
pub use lexicon::personal_word;
pub(crate) use store::ProfileChanges;
pub use store::storage_dir;

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Config {
    pub options: BTreeMap<String, String>,
    pub lists: BTreeMap<String, BTreeMap<String, String>>,
}

pub const LISTS: &[(&str, &str)] = &[
    ("words", "Мой словарь"),
    ("exceptions", "Исключения"),
    ("rules", "Правила"),
    ("expansions", "Автозамены"),
    ("hotkeys", "Горячие клавиши"),
    ("translit", "Транслитерация"),
    ("search-exceptions", "Исключения поиска"),
];

// The schema supplies both the controls and their defaults. Values in the
// options map only override defaults, so new settings need no migration.
macro_rules! settings {
    ($(($key:literal, $label:literal, $kind:literal, $default:literal)),* $(,)?) => {
        pub fn options() -> &'static [(&'static str, &'static str, &'static str)] {
            &[$(($key, $label, $kind)),*]
        }

        fn default_value(key: &str) -> &'static str {
            match key { $($key => $default,)* _ => "" }
        }
    };
}

settings! {
    ("auto", "Автоматическое исправление", "bool", "true"),
    ("hotkeys-with-auto", "Отключать сочетания вместе с автоматикой", "bool", "false"),
    ("ignore-backspace", "Не исправлять слово после Backspace", "bool", "false"),
    ("ignore-delete", "Не исправлять слово после Delete", "bool", "false"),
    ("ignore-arrows", "Не исправлять слово после стрелок", "bool", "false"),
    ("ignore-tab", "Не исправлять по Tab", "bool", "false"),
    ("ignore-enter", "Не исправлять по Enter", "bool", "false"),
    ("system-input", "Системный ввод через IBus", "bool", "false"),
    ("autostart", "Запускать при входе", "bool", "false"),
    ("floating", "Плавающий индикатор", "bool", "false"),
    ("pinned", "Закрепить индикатор", "bool", "false"),
    ("autohide", "Скрывать индикатор после набора", "bool", "false"),
    ("sounds", "Звуки", "bool", "false"),
    ("hints", "Подсказки в поле проверки", "bool", "true"),
    ("notifications", "Уведомления", "bool", "true"),
    ("notify-corrections", "Уведомлять об автоисправлениях", "bool", "false"),
    ("updates", "Проверять обновления", "bool", "false"),
    ("beta", "Предварительные версии", "bool", "false"),
    ("search-typing", "Открывать поиск при наборе", "bool", "false"),
    ("search-double-click", "Поиск по двойному щелчку", "bool", "false"),
    ("learning", "Предлагать новые правила", "bool", "false"),
    ("double-caps", "Исправлять две прописные буквы", "bool", "false"),
    ("caps-lock", "Исправлять случайный Caps Lock", "bool", "false"),
    ("double-space", "Запятая по двойному пробелу", "bool", "false"),
    ("expand", "Автозамены", "bool", "true"),
    ("expansion-hints", "Подсказки при вставке шаблона", "bool", "true"),
    ("history", "История буфера", "bool", "false"),
    ("clipboard-preview", "Показывать результат преобразования буфера", "bool", "false"),
    ("single-line", "Исправлять однострочные поля GTK", "bool", "false"),
    ("diary", "Дневник", "bool", "false"),
    ("diary-on-copy", "Записывать при копировании в редакторе", "bool", "false"),
    ("history-persist", "Сохранять историю после выхода", "bool", "false"),
    ("switch-selection", "Менять язык после исправления выделения", "bool", "true"),
    ("indicator", "Вид индикатора", "letters|flags", "letters"),
    ("language", "Режим раскладки", "system|global|app", "system"),
    ("tap-shift-left", "Короткое нажатие левого Shift", "off|toggle|en|ru", "off"),
    ("tap-shift-right", "Короткое нажатие правого Shift", "off|toggle|en|ru", "off"),
    ("tap-ctrl-left", "Короткое нажатие левого Ctrl", "off|toggle|en|ru", "off"),
    ("tap-ctrl-right", "Короткое нажатие правого Ctrl", "off|toggle|en|ru", "off"),
    ("tap-alt-left", "Короткое нажатие левого Alt", "off|toggle|en|ru", "off"),
    ("tap-alt-right", "Короткое нажатие правого Alt", "off|toggle|en|ru", "off"),
    ("caps-action", "Caps Lock в текстовом поле", "system|disable|scroll|toggle|en|ru", "system"),
    ("search-engine", "Поисковая система", "yandex|duckduckgo|translate|market|maps|images|wikipedia-ru|wikipedia-en", "yandex"),
    ("layout-ru", "Русская раскладка", "ru|ru_mac", "ru"),
    ("layout-en", "Английская раскладка", "us|gb", "us"),
    ("search-site", "Сайт для поиска", "text", ""),
    ("diary-days", "Срок хранения дневника в днях", "number", "30"),
    ("diary-words", "Минимум слов для дневника", "number", "3"),
    ("learning-count", "Отмен до предложения правила", "number", "2"),
    ("sound-auto", "Звук автоисправления", "text", "system"),
    ("sound-undo", "Звук отмены", "text", "system"),
    ("sound-ru", "Звук перехода на русский", "text", "system"),
    ("sound-en", "Звук перехода на английский", "text", "system"),
    ("sound-typo", "Звук опечатки", "text", "system"),
    ("sound-key", "Звук нажатия клавиши", "text", "system"),
    ("sound-convert", "Звук ручного исправления", "text", "system"),
    ("sound-expand", "Звук автозамены", "text", "system"),
}

// These switches require separate, explicit consent on each machine.
const LOCAL_ONLY: &[&str] = &[
    "system-input",
    "autostart",
    "diary",
    "diary-on-copy",
    "history",
    "history-persist",
    "clipboard-preview",
    "single-line",
    "diary-days",
];

pub fn valid_site(site: &str) -> bool {
    site.is_empty()
        || (site.len() <= 253
            && site.contains('.')
            && site.split('.').all(|label| {
                (1..=63).contains(&label.len())
                    && !label.starts_with('-')
                    && !label.ends_with('-')
                    && label.chars().all(|c| c.is_alphanumeric() || c == '-')
            }))
}

fn kind(key: &str) -> Result<&'static str, String> {
    options()
        .iter()
        .find(|field| field.0 == key)
        .map(|field| field.2)
        .ok_or_else(|| "Неизвестный параметр. Список настроек доступен по команде keys.".into())
}

fn check_option(key: &str, value: &str) -> Result<(), String> {
    let choice = kind(key)?;
    let invalid = |expected: &str| format!("Параметр {key} принимает {expected}.");
    match choice {
        "bool" if !matches!(value, "true" | "false") => return Err(invalid("true или false")),
        "number" => {
            if !value.bytes().all(|b| b.is_ascii_digit())
                || !matches!(value.parse::<u16>(), Ok(1..=3650))
            {
                return Err(invalid("целое число от 1 до 3650"));
            }
        }
        "text" if key == "search-site" => {
            if !valid_site(value) {
                return Err(invalid("домен без схемы и пути или пустую строку"));
            }
        }
        "text" => {
            let path = Path::new(value);
            let wav = path.is_absolute()
                && path
                    .extension()
                    .is_some_and(|ext| ext.eq_ignore_ascii_case("wav"))
                && !value.chars().any(char::is_control);
            if !matches!(value, "system" | "off") && !wav {
                return Err(invalid("off, system или абсолютный путь к файлу WAV"));
            }
        }
        "bool" => (),
        values if !values.split('|').any(|v| v == value) => return Err(invalid(values)),
        _ => (),
    }
    Ok(())
}

#[link(name = "libgtk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gtk_accelerator_parse(s: *const libc::c_char, key: *mut u32, modifiers: *mut u32);
    fn gtk_accelerator_valid(key: u32, modifiers: u32) -> libc::c_int;
}

fn parse_accelerator(value: &str) -> Result<(u32, u32), String> {
    const BAD: &str = "Укажите сочетание клавиш в формате GTK, например <Control>j.";
    // The Primary alias resolves through the active display, which a CLI
    // running outside a graphical session need not have.
    if value.to_ascii_lowercase().contains("<primary>") {
        return Err("Вместо <Primary> укажите <Control>.".into());
    }
    let raw = std::ffi::CString::new(value).map_err(|_| BAD)?;
    let (mut key, mut mods) = (0, 0);
    // SAFETY: NUL terminated input, both output pointers live for this call.
    unsafe { gtk_accelerator_parse(raw.as_ptr(), &mut key, &mut mods) };
    if key == 0 {
        return Err(BAD.into());
    }
    Ok((key, mods))
}

pub(crate) fn accelerator(value: &str) -> Result<(u32, u32), String> {
    let (key, mods) = parse_accelerator(value)?;
    if unsafe { gtk_accelerator_valid(key, mods) } == 0 {
        return Err("GTK не принимает это сочетание. Укажите другое, например <Control>j.".into());
    }
    Ok((key, mods))
}

fn check_list(list: &str) -> Result<(), String> {
    LISTS
        .iter()
        .any(|entry| entry.0 == list)
        .then_some(())
        .ok_or_else(|| "Неизвестный список. Имена списков доступны по команде keys.".into())
}

impl Config {
    pub fn load() -> Result<Self, String> {
        store::load(&storage_dir()?)
    }

    pub fn get(&self, key: &str) -> &str {
        self.options
            .get(key)
            .map_or_else(|| default_value(key), String::as_str)
    }

    pub fn enabled(&self, key: &str) -> bool {
        self.get(key) == "true"
    }

    pub fn hotkeys_enabled(&self) -> bool {
        self.enabled("auto") || !self.enabled("hotkeys-with-auto")
    }

    pub fn notify_corrections(&self) -> bool {
        self.enabled("notifications") && self.enabled("notify-corrections")
    }

    /// Literal rules are case-insensitive. An explicit "=" or "~" controls
    /// case. Whole words win over prefixes, then substrings, then length.
    pub fn rule(&self, word: &str) -> Option<&str> {
        let map = self.lists.get("rules")?;
        let lower = word.to_lowercase();
        map.iter()
            .filter_map(|(pattern, action)| {
                let (sensitive, key) = match pattern.as_bytes().first() {
                    Some(b'=') => (true, &pattern[1..]),
                    Some(b'~') => (false, &pattern[1..]),
                    _ => (false, pattern.as_str()),
                };
                let (weight, needle) = if let Some(v) = key.strip_prefix("prefix:") {
                    (2, v)
                } else if let Some(v) = key.strip_prefix("contains:") {
                    (1, v)
                } else {
                    (3, key)
                };
                let folded;
                let (input, needle) = if sensitive {
                    (word, needle)
                } else {
                    folded = needle.to_lowercase();
                    (lower.as_str(), folded.as_str())
                };
                let hit = match weight {
                    3 => input == needle,
                    2 => input.starts_with(needle),
                    _ => input.contains(needle),
                };
                (hit && action != "off" && !needle.is_empty()).then_some((
                    (weight, needle.chars().count(), sensitive, action == "keep"),
                    action.as_str(),
                ))
            })
            .max_by_key(|r| r.0)
            .map(|r| r.1)
    }

    fn validate(&self) -> Result<(), String> {
        if self.enabled("diary-on-copy") && !self.enabled("diary") {
            return Err(
                "Сначала включите дневник. Запись при копировании разрешается отдельно.".into(),
            );
        }
        for (key, value) in &self.options {
            check_option(key, value)?;
        }
        for (list, entries) in &self.lists {
            check_list(list)?;
            if list == "translit" && !crate::transform::unambiguous(self) {
                return Err("Такая транслитерация уже назначена другой букве.".into());
            }
            let mut used = BTreeSet::new();
            for (key, value) in entries {
                if key.trim().is_empty()
                    || key.chars().any(char::is_control)
                    || value.is_empty()
                    || value.contains('\0')
                {
                    return Err("Нужны непустые ключ и значение без нулевых символов.".into());
                }
                match list.as_str() {
                    "words" if lexicon::language(key) != Some(value.as_str()) => {
                        return Err(
                            "Для словаря укажите слово строчными буквами и его язык EN или RU."
                                .into(),
                        );
                    }
                    "exceptions" | "search-exceptions"
                        if matches!(key.as_str(), "title:" | "id:" | "dir:")
                            || key
                                .strip_prefix("dir:")
                                .is_some_and(|v| !v.starts_with('/')) =>
                    {
                        return Err("Для исключения нужны имя, непустой заголовок, идентификатор или абсолютный путь.".into());
                    }
                    "exceptions" | "search-exceptions"
                        if !matches!(value.as_str(), "all" | "auto") =>
                    {
                        return Err("Для исключения укажите режим all или auto.".into());
                    }
                    "translit" => {
                        if key.chars().count() != 1
                            || !key.chars().all(|c| matches!(c, 'а'..='я' | 'ё'))
                            || value.len() > 12
                            || !value.bytes().all(|c| c.is_ascii_lowercase())
                        {
                            return Err("Нужны одна строчная русская буква и уникальное сочетание латинских букв.".into());
                        }
                    }
                    "rules"
                        if matches!(
                            key.trim_start_matches(['~', '=']),
                            "" | "prefix:" | "contains:"
                        ) || !matches!(value.as_str(), "keep" | "switch" | "off") =>
                    {
                        return Err(
                            "Нужно непустое правило с действием keep, switch или off.".into()
                        );
                    }
                    "hotkeys" => {
                        if !matches!(
                            key.as_str(),
                            "search"
                                | "settings"
                                | "show"
                                | "toggle-auto"
                                | "toggle-sound"
                                | "diary-view"
                                | "expansion-add"
                                | "expansion-pick"
                                | "convert-word"
                                | "convert-selection"
                                | "pause"
                                | "convert"
                                | "undo"
                                | "case"
                                | "translit"
                                | "words"
                                | "switch"
                                | "maximize"
                                | "minimize"
                                | "expand"
                                | "accept-rule"
                                | "reject-rule"
                                | "paste-plain"
                                | "copy-translit"
                                | "copy-convert"
                                | "history-add"
                                | "history-pick"
                                | "diary-add"
                                | "diary-clipboard"
                        ) {
                            return Err("Неизвестная команда. См. layout-switcher --help.".into());
                        }
                        if !used.insert(accelerator(value)?) {
                            return Err("Сочетание уже назначено другой команде.".into());
                        }
                    }
                    _ => (),
                }
            }
        }
        Ok(())
    }

    fn summary(&self) -> Result<String, String> {
        let fields: BTreeMap<_, _> = options()
            .iter()
            .map(|&(key, _, kind)| {
                (
                    key,
                    if kind == "text" {
                        "скрыто"
                    } else {
                        self.get(key)
                    },
                )
            })
            .collect();
        let counts: BTreeMap<_, _> = LISTS
            .iter()
            .map(|&(key, _)| (key, self.lists.get(key).map_or(0, BTreeMap::len)))
            .collect();
        serde_json::to_string_pretty(&serde_json::json!({"options": fields, "lists": counts}))
            .map_err(|_| "Не удалось сформировать сводку.".into())
    }

    // Only the shortcuts preset reports how many missing commands were filled.
    fn apply(&mut self, args: &[&str]) -> Result<Option<usize>, String> {
        let previous = matches!(
            args,
            ["shortcuts"] | ["put", "hotkeys", _, _] | ["import", _]
        )
        .then(|| self.lists.get("hotkeys").cloned().unwrap_or_default());
        match args {
            ["set", key, value] => {
                self.options.insert((*key).into(), (*value).into());
            }
            ["reset", "hotkeys"] => {
                self.lists.remove("hotkeys");
            }
            ["reset", key] => {
                kind(key)?;
                self.options.remove(*key);
            }
            ["shortcuts"] => {
                let keys = self.lists.entry("hotkeys".into()).or_default();
                for (action, letter) in [("convert", 'j'), ("undo", 'k'), ("switch", 'l')] {
                    keys.entry(action.into())
                        .or_insert_with(|| format!("<Control><Alt><Shift>{letter}"));
                }
            }
            ["learn", input] => {
                let (word, language) = personal_word(input)?;
                self.lists
                    .entry("words".into())
                    .or_default()
                    .insert(word, language.into());
            }
            ["put", list, key, value] => {
                self.lists
                    .entry((*list).into())
                    .or_default()
                    .insert((*key).into(), (*value).into());
            }
            ["remove", list, key] => {
                check_list(list)?;
                let normalized;
                let key = if *list == "words" {
                    normalized = personal_word(key)?.0;
                    normalized.as_str()
                } else {
                    *key
                };
                let entries = self
                    .lists
                    .get_mut(*list)
                    .ok_or("В списке нет такой записи.")?;
                entries.remove(key).ok_or("В списке нет такой записи.")?;
                if entries.is_empty() {
                    self.lists.remove(*list);
                }
            }
            ["import", file] => {
                let mut next = store::import(Path::new(file))?;
                for &key in LOCAL_ONLY {
                    next.options.remove(key);
                    if let Some(value) = self.options.get(key) {
                        next.options.insert(key.into(), value.clone());
                    }
                }
                *self = next;
            }
            _ => return Err("Неверная команда настройки. См. справку --help.".into()),
        }
        if matches!(args, ["set", "diary", "false"] | ["reset", "diary"]) {
            self.options.remove("diary-on-copy");
        }
        // Check before GTK validation so reserved chords such as Alt+Tab
        // explain which Cinnamon action already owns them.
        let mut added = None;
        if let (Some(old), Some(new)) = (previous, self.lists.get("hotkeys")) {
            shortcuts::check(&old, new)?;
            if args == ["shortcuts"] {
                added = Some(new.len() - old.len());
            }
        }
        self.validate()?;
        Ok(added)
    }
}

/// The caller already owns config.lock for this profile.
pub(crate) fn disable_diary_locked(root: &Path) -> Result<(), String> {
    let mut cfg = store::load(root)?;
    cfg.options.remove("diary");
    cfg.options.remove("diary-on-copy");
    store::save(root, &cfg, false)
}

/// Never overwrite a template or publish a stale editor selection.
pub(crate) fn add_template(expected: &Config, key: &str, body: &str) -> Result<(), String> {
    let dir = storage_dir()?;
    let _lock = store::try_lock(&dir)?;
    let mut cfg = store::load(&dir)?;
    if &cfg != expected
        || cfg
            .lists
            .get("expansions")
            .is_some_and(|m| m.contains_key(key))
    {
        return Err("Настройки изменились или сокращение занято.".into());
    }
    cfg.apply(&["put", "expansions", key, body])?;
    store::save(&dir, &cfg, false)
}

pub fn command(args: &[String]) -> Result<String, String> {
    let words: Vec<_> = args.iter().map(String::as_str).collect();
    match words.as_slice() {
        ["config"] => Config::load()?.summary(),
        ["get", key] => {
            kind(key)?;
            Ok(Config::load()?.get(key).into())
        }
        ["list", list] => {
            check_list(list)?;
            let config = Config::load()?;
            let entries = config.lists.get(*list).cloned().unwrap_or_default();
            serde_json::to_string_pretty(&entries).map_err(|_| "Не удалось открыть список.".into())
        }
        ["export", file] => {
            let mut portable = Config::load()?;
            for &key in LOCAL_ONLY {
                portable.options.remove(key);
            }
            store::export(Path::new(file), portable)?;
            Ok(
                "Профиль сохранён без автозапуска и разрешений на запись истории и дневника."
                    .into(),
            )
        }
        args => {
            let dir = storage_dir()?;
            let _guard = store::lock(&dir)?;
            let mut config = store::load(&dir)?;
            let memory = |c: &Config| (c.enabled("history"), c.enabled("history-persist"));
            let before_memory = memory(&config);
            let added = config.apply(args)?;
            if added == Some(0) {
                return Ok("Все три команды уже настроены.".into());
            }
            if memory(&config) != before_memory {
                crate::records::reset_history_memory()?;
            }
            let autostart = matches!(args, ["set", "autostart", _] | ["reset", "autostart"]);
            store::save(&dir, &config, autostart)?;
            if let ["learn", input] = args {
                let (word, lang) = personal_word(input)?;
                return Ok(lexicon::feedback(&config, &word, lang));
            }
            Ok(match added {
                Some(n) => format!("Добавлено сочетаний — {n}."),
                None => "Настройки сохранены.".into(),
            })
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn correction_notices_are_opt_in_and_respect_the_master_switch() {
        let mut cfg = Config::default();
        assert!(cfg.enabled("notifications"));
        assert!(!cfg.notify_corrections());
        cfg.apply(&["set", "notify-corrections", "true"]).unwrap();
        assert!(cfg.notify_corrections());
        cfg.apply(&["set", "notifications", "false"]).unwrap();
        assert!(!cfg.notify_corrections());
        cfg.apply(&["set", "notifications", "true"]).unwrap();
        assert!(cfg.notify_corrections());
        cfg.apply(&["reset", "notify-corrections"]).unwrap();
        assert!(!cfg.notify_corrections());
    }

    #[test]
    fn all_settings_can_be_read_changed_and_reset() {
        let mut cfg = Config::default();
        let mut names = BTreeSet::new();
        for &(key, _, kind) in options() {
            assert!(names.insert(key));
            let original = cfg.get(key).to_owned();
            check_option(key, &original).unwrap();
            let value = match kind {
                "bool" if original == "false" => "true",
                "bool" => "false",
                "text" if key == "search-site" => "пример.рф",
                "text" => "off",
                "number" => "10",
                choices => choices.split('|').find(|s| *s != original).unwrap(),
            };
            if key == "diary-on-copy" {
                cfg.apply(&["set", "diary", "true"]).unwrap();
            }
            cfg.apply(&["set", key, value]).unwrap();
            assert_eq!(cfg.get(key), value);
            cfg.apply(&["reset", key]).unwrap();
            if key == "diary-on-copy" {
                cfg.apply(&["reset", "diary"]).unwrap();
            }
            assert_eq!(cfg.get(key), original);
        }
        assert_eq!(cfg, Config::default());
    }
}
#[cfg(test)]
mod rule_tests {
    use super::*;
    #[test]
    fn priority_case_and_disabled_rules() {
        let mut cfg = Config::default();
        for (k, v) in [
            ("contains:bc", "keep"),
            ("prefix:ab", "switch"),
            ("abc", "keep"),
            ("=ABC", "switch"),
            ("abcd", "off"),
        ] {
            cfg.lists
                .entry("rules".into())
                .or_default()
                .insert(k.into(), v.into());
        }
        for (word, action) in [
            ("ABC", "switch"),
            ("abc", "keep"),
            ("xabc", "keep"),
            ("abcd", "switch"),
        ] {
            assert_eq!(cfg.rule(word), Some(action));
        }
        assert_eq!(cfg.rule("xyz"), None);
    }
}
