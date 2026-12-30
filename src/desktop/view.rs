#![allow(unsafe_op_in_unsafe_fn)]
use crate::{
    config::{self, Config},
    gtk::*,
};
use std::ptr;

const TABS: &[(&str, &str, &str)] = &[
    ("home", "Обзор", "input-keyboard-symbolic"),
    ("settings", "Настройки", "preferences-system-symbolic"),
    ("lists", "Правила и клавиши", "view-list-symbolic"),
    (
        "indicator",
        "Индикация",
        "preferences-desktop-display-symbolic",
    ),
    ("sounds", "Звуки", "audio-volume-high-symbolic"),
    ("search", "Поиск", "edit-find-symbolic"),
    ("privacy", "Приватность", "changes-prevent-symbolic"),
    ("profile", "Профиль", "avatar-default-symbolic"),
    ("help", "Справка", "help-browser-symbolic"),
];
fn page(key: &str) -> &'static str {
    match key {
        "auto" => "home",
        "hints" | "notifications" | "notify-corrections" | "floating" | "pinned" | "autohide"
        | "indicator" => "indicator",
        "sounds" => "sounds",
        "clipboard-preview" | "diary" | "history" | "history-persist" | "diary-words"
        | "diary-days" | "diary-on-copy" => "privacy",
        "updates" | "beta" => "profile",
        k if k.starts_with("search-") => "search",
        k if k.starts_with("sound-") => "sounds",
        _ => "settings",
    }
}
fn translated(value: &str) -> &str {
    match value {
        "off" => "Выключено",
        "toggle" => "Переключить RU ⇄ EN",
        "en" => "Английская",
        "disable" => "Игнорировать регистр",
        "scroll" => "Регистр по Scroll Lock",
        "letters" => "Буквы",
        "flags" => "Флаги",
        "yandex" => "Яндекс",
        "duckduckgo" => "DuckDuckGo",
        "translate" => "Яндекс Переводчик",
        "market" => "Яндекс Маркет",
        "maps" => "Яндекс Карты",
        "images" => "Яндекс Картинки",
        "wikipedia-ru" => "Википедия RU",
        "wikipedia-en" => "Википедия EN",
        "system" => "Системный",
        "global" => "Общий",
        "app" => "Для приложения",
        "ru" => "ЙЦУКЕН",
        "ru_mac" => "Русская Mac",
        "us" => "США",
        "gb" => "Британская",
        other => other,
    }
}
pub struct View {
    pub window: P,
    pub pause: P,
    pub status: P,
    pub notice: P,
    pub no_tray: P,
    pub ru: P,
    pub en: P,
    pub pair: P,
    pub sample: P,
    pub result: P,
    pub query: P,
    pub suggestion: P,
    pub recipient: P,
    pub list: P,
    pub words: WordEditor,
    other_lists: P,
    pub items: P,
    pub key: P,
    pub value: P,
    pub usage: P,
    pub file: P,
    stack: P,
    buttons: Vec<(&'static str, P)>,
    pub fields: Vec<(&'static str, &'static str, P)>,
}

// Keep the draft independent of the saved-word selector. Refreshing the
// profile or deleting a saved word must never overwrite text being typed.
pub struct WordEditor {
    panel: P,
    pub input: P,
    example: P,
    pub items: P,
    remove: P,
}

impl WordEditor {
    unsafe fn new(parent: P) -> Self {
        let panel = pack(parent, gtk_box_new(1, 10), false);
        hint(
            panel,
            "Введите слово в правильной раскладке и нажмите Enter.",
        );
        let add = row(panel, 8);
        let input = entry(add, "Например, rust");
        on(input, "changed", "word-preview");
        on(input, "activate", "learn-word");
        mark(button(add, "Запомнить", "learn-word"), "primary", true);
        let example = label(panel, "", "result", false);
        gtk_label_set_ellipsize(example, 3);
        let saved = row(panel, 8);
        let items = pack(saved, gtk_combo_box_text_new(), true);
        on(items, "changed", "word-pick");
        let remove = button(saved, "Удалить", "forget-word");
        Self {
            panel,
            input,
            example,
            items,
            remove,
        }
    }

    pub unsafe fn preview(&self, cfg: &Config) {
        let input = read(self.input);
        let text = if input.is_empty() {
            "Пример исправления    кгые → rust".into()
        } else {
            match config::personal_word(&input) {
                Ok((word, lang)) => {
                    let (typed, _) = crate::actions::preview(cfg, &word, lang, true);
                    format!("Клавиши    {typed} → {word}")
                }
                Err(message) => message,
            }
        };
        set(self.example, &text);
        gtk_widget_set_tooltip_text(self.example, c(&text).as_ptr());
    }

    pub unsafe fn pick(&self) {
        gtk_widget_set_sensitive(self.remove, (!selected(self.items).is_empty()).into());
    }

    unsafe fn reload(&self, cfg: &Config) {
        let old = selected(self.items);
        let words = cfg.lists.get("words");
        let count = words.map_or(0, |entries| entries.len());
        gtk_combo_box_text_remove_all(self.items);
        add_choice(self.items, "", &format!("Сохранённые слова · {count}"));
        if let Some(entries) = words {
            for word in entries.keys() {
                add_choice(self.items, word, word);
            }
        }
        select(self.items, "");
        if !old.is_empty() {
            select(self.items, &old);
        }
        gtk_widget_set_sensitive(self.items, (count > 0).into());
        self.pick();
        self.preview(cfg);
    }
}

unsafe fn settings_group(panel: P, title: &str) -> P {
    let section = pack(panel, gtk_box_new(1, 6), false);
    label(section, title, "group-title", false);
    let group = pack(section, gtk_box_new(1, 0), false);
    mark(group, "settings-group", true);
    group
}

unsafe fn settings_row(group: P) -> P {
    let line = row(group, 10);
    mark(line, "setting-row", true);
    line
}

impl View {
    pub unsafe fn new() -> Self {
        css(include_str!("style.css"));
        let window = gtk_window_new(0);
        crate::brand::titlebar(window);
        gtk_window_set_title(window, c"RЯ Switch".as_ptr());
        gtk_window_set_default_size(window, 794, 554);
        gtk_window_set_position(window, 1);
        gtk_widget_add_events(window, 1 << 16); // GDK_PROPERTY_CHANGE_MASK
        close_to_tray(window);
        g_signal_connect_data(
            window,
            c"map-event".as_ptr(),
            mapped as *const (),
            ptr::null_mut(),
            ptr::null(),
            0,
        );
        let root = gtk_box_new(0, 0);
        gtk_container_add(window, root);
        mark(root, "layout-root", true);
        let sidebar = pack(root, gtk_box_new(1, 0), false);
        mark(sidebar, "side", true);
        let side = pack(sidebar, gtk_box_new(1, 5), true);
        gtk_container_set_border_width(side, 12);
        let right = pack(root, gtk_box_new(1, 0), true);
        let stack = pack(right, gtk_stack_new(), true);
        gtk_stack_set_homogeneous(stack, 0);
        let notice = label(right, "", "notice", false);
        gtk_label_set_ellipsize(notice, 3);
        let mut buttons = Vec::new();
        let mut fields = Vec::new();
        let mut pages = std::collections::BTreeMap::new();
        for &(name, title, symbol) in TABS {
            let b = pack(side, gtk_button_new(), false);
            on(b, "clicked", &format!("page/{name}"));
            let line = gtk_box_new(0, 10);
            gtk_container_add(b, line);
            pack(
                line,
                gtk_image_new_from_icon_name(c(symbol).as_ptr(), 1),
                false,
            );
            label(line, title, "", true);
            mark(b, "nav", true);
            buttons.push((name, b));
            let scroll = gtk_scrolled_window_new(ptr::null_mut(), ptr::null_mut());
            gtk_stack_add_named(stack, scroll, c(name).as_ptr());
            let panel = gtk_box_new(1, if name == "sounds" { 7 } else { 13 });
            gtk_container_set_border_width(panel, 22);
            gtk_container_add(scroll, panel);
            pages.insert(name, panel);
            if name != "home" {
                label(panel, title, "title", false);
            }
        }
        let status = label(side, "", "hint", true);
        mark(status, "side-status", true);
        gtk_widget_set_valign(status, 2);
        let side_actions = pack(side, gtk_box_new(1, 6), false);
        mark(side_actions, "side-actions", true);
        let pause = button(side_actions, "Приостановить", "toggle-pause");
        button(side_actions, "Выйти", "stop");

        let home = pages["home"];
        label(home, "Раскладка клавиатуры", "title", false);
        let hero = pack(home, gtk_box_new(1, 10), false);
        mark(hero, "hero", true);
        let lang = row(hero, 12);
        let en = label(lang, "EN", "key", false);
        label(lang, "⇄", "swap", false);
        let ru = label(lang, "RU", "key", false);
        label(lang, "", "", true);
        mark(button(lang, "Открыть Xed", "open-xed"), "launch", true);
        let pair = label(hero, "", "muted", false);
        let no_tray = hint(pages["indicator"], "");
        hint(
            pages["indicator"],
            "Щелчок по индикатору меняет язык. Перемещайте его правой кнопкой мыши.",
        );
        hint(
            pages["privacy"],
            "История и дневник независимы. Разрешение записи при копировании действует только в подключённых полях GTK 3. Отключение дневника отзывает его.",
        );
        button(row(pages["privacy"], 0), "Открыть дневник", "diary-view");
        hint(
            pages["sounds"],
            "Введите system для системного сигнала, off для тишины или полный путь к WAV. Подтвердите галочкой или Enter. Кнопка ▶ проигрывает сохранённый сигнал.",
        );
        hint(
            pages["settings"],
            "Короткие нажатия и Caps Lock действуют в подключённых полях GTK 3. Системные клавиши вне редактора работают как обычно.",
        );
        let about = row(pages["profile"], 12);
        pack(about, crate::brand::image(48), false);
        let details = pack(about, gtk_box_new(1, 4), true);
        label(
            details,
            concat!("RЯ Switch ", env!("CARGO_PKG_VERSION")),
            "section",
            false,
        );
        hint(details, "Проверка версии по локальным данным APT");
        let help = pages["help"];
        for (topic, body) in [
            (
                "Первые шаги",
                "На вкладке «Обзор» введите ghbdtn и нажмите «Исправить». Для проверки в документе откройте Xed кнопкой на этой вкладке. Наберите ghbdtn и пробел.",
            ),
            (
                "Системный ввод",
                "В настройках включите «Системный ввод через IBus». Проверьте статус подключения слева. В обычном поле с поддержкой замены текста наберите ghbdtn и пробел. Ctrl+Alt+J меняет последнее слово, Ctrl+Alt+U отменяет замену. В защищённых полях, программах без IBus и полях без поддержки исправления системный режим не работает.",
            ),
            (
                "Клавиши и отмена",
                "В разделе «Правила и клавиши» нажмите «Добавить сочетания». Ctrl + Alt + Shift вместе с J исправляет текст, K отменяет последнюю правку, L меняет язык. Свои назначения можно посмотреть в списке сочетаний.",
            ),
            (
                "Поиск",
                "В подключённой области только для чтения первая буква или двойной щелчок по слову могут открыть поиск. Включите эти действия отдельно на вкладке «Поиск». Запрос уходит в браузер только по кнопке «Искать в браузере».",
            ),
            (
                "Приватность",
                "Для полного исключения добавьте имя программы и значение all в список исключений. Дневник и история включаются отдельно. Сброс дневника удаляет его записи и пароль.",
            ),
            (
                "Работа в фоне",
                "Крестик скрывает окно. Чтобы открыть его снова, нажмите значок в трее или выполните layout-switcher show. «Приостановить» временно отключает обработку, а «Выйти» завершает работу.",
            ),
        ] {
            label(help, topic, "section", false);
            let paragraph = hint(help, body);
            gtk_label_set_max_width_chars(paragraph, 64);
        }
        button(row(help, 0), "О программе", "page/profile");
        let search = pages["search"];
        let query = entry(row(search, 0), "Введите запрос");
        on(query, "changed", "query");
        let recipient = hint(search, "");
        gtk_label_set_ellipsize(recipient, 3);
        let quick = row(search, 10);
        let suggestion = button(quick, "Подсказка", "suggestion");
        let submit = pack(
            quick,
            gtk_button_new_with_label(c"Искать в браузере".as_ptr()),
            false,
        );
        mark(submit, "primary", true);
        button(quick, "Очистить", "clear");
        let settings = pages["settings"];
        let startup = settings_group(settings, "Системный ввод и запуск");
        let correction = settings_group(settings, "Исправление текста");
        let ignore = settings_group(settings, "Когда пропускать исправление");
        let learning = settings_group(settings, "Правила и автозамены");
        let languages = settings_group(settings, "Раскладки");
        let taps = settings_group(settings, "Короткое нажатие клавиши");

        // Share natural widths across the two modifier columns and the
        // layout selectors, even with a larger font or a different theme.
        let choices = gtk_size_group_new(1); // GTK_SIZE_GROUP_HORIZONTAL
        let sound_labels = gtk_size_group_new(1);
        let headers = settings_row(taps);
        mark(headers, "column-headings", true);
        label(headers, "Клавиша", "", true);
        for title in ["Левая", "Правая"] {
            let heading = label(headers, title, "", false);
            gtk_size_group_add_widget(choices, heading);
        }
        let mut modifiers = std::collections::BTreeMap::new();
        for (prefix, title) in [
            ("tap-shift", "Shift"),
            ("tap-ctrl", "Ctrl"),
            ("tap-alt", "Alt"),
        ] {
            let r = settings_row(taps);
            label(r, title, "", true);
            modifiers.insert(prefix, r);
        }
        for &(key, title, kind) in config::options() {
            let tab = page(key);
            let modifier = key
                .rsplit_once('-')
                .and_then(|(prefix, _)| modifiers.get(prefix));
            let r = if let Some(&line) = modifier {
                line
            } else {
                let r = if tab == "settings" {
                    settings_row(match key {
                        "system-input" | "autostart" => startup,
                        k if k.starts_with("ignore-") => ignore,
                        "language" | "layout-ru" | "layout-en" | "caps-action" => languages,
                        "learning" | "learning-count" | "expand" | "expansion-hints" => learning,
                        _ => correction,
                    })
                } else {
                    row(pages[tab], 8)
                };
                // Only the path entry grows. A shared label width aligns it
                // with all other sound rows, regardless of the GTK font.
                let sound = key.starts_with("sound-");
                let name = label(r, title, "", !sound);
                gtk_label_set_line_wrap(name, 1);
                gtk_label_set_max_width_chars(name, 28);
                if sound {
                    gtk_size_group_add_widget(sound_labels, name);
                }
                r
            };
            let event = format!("set/{key}");
            let w = match kind {
                "bool" => {
                    let w = pack(r, gtk_switch_new(), false);
                    gtk_widget_set_valign(w, 3);
                    on(w, "notify::active", &event);
                    w
                }
                "number" | "text" => {
                    let r = if kind == "number" {
                        pack(r, gtk_box_new(0, 6), false)
                    } else {
                        r
                    };
                    let w = entry(
                        r,
                        if kind == "number" {
                            "1–3650"
                        } else if key == "search-site" {
                            "example.org"
                        } else {
                            "Путь к WAV"
                        },
                    );
                    if kind == "number" {
                        gtk_entry_set_width_chars(w, 5);
                    }
                    on(w, "activate", &event);
                    icon(r, "object-select-symbolic", "Применить", &event);
                    if let Some(evt) = key.strip_prefix("sound-") {
                        icon(
                            r,
                            "media-playback-start-symbolic",
                            "Прослушать",
                            &format!("play/{evt}"),
                        );
                        icon(r, "edit-undo-symbolic", "Сбросить", &format!("reset/{key}"));
                    }
                    w
                }
                _ => {
                    let w = pack(r, gtk_combo_box_text_new(), false);
                    if tab == "settings" {
                        mark(w, "setting-choice", true);
                        gtk_widget_set_valign(w, 3);
                        gtk_size_group_add_widget(choices, w);
                        if modifier.is_some() {
                            accessible_name(w, title);
                            if key.ends_with("-left") {
                                gtk_box_reorder_child(r, w, 1);
                            }
                        }
                    }
                    for v in kind.split('|') {
                        let text = match (key, v) {
                            ("caps-action", "system") => "Как в системе",
                            ("caps-action", "ru") => "Русская",
                            (_, "ru") if key.starts_with("tap-") => "Русская",
                            _ => translated(v),
                        };
                        add_choice(w, v, text)
                    }
                    on(w, "changed", &event);
                    w
                }
            };
            gtk_widget_set_tooltip_text(w, c(title).as_ptr());
            fields.push((key, kind, w));
        }
        g_object_unref(choices);
        g_object_unref(sound_labels);
        let widget = |key: &str| {
            fields
                .iter()
                .find(|f| f.0 == key)
                .expect("search fields in schema")
                .2
        };
        on_submit(
            submit,
            [query, widget("search-site"), widget("search-engine")],
        );
        label(home, "Проверка ввода", "section", false);
        let sample = entry(row(home, 0), "Попробуйте ghbdtn или руддщ");
        mark(sample, "test", true);
        on(sample, "changed", "preview");
        on(sample, "activate", "apply");
        let result = label(home, "", "result", false);
        gtk_label_set_ellipsize(result, 3);
        let tools = row(home, 8);
        mark(button(tools, "Исправить", "apply"), "primary", true);
        button(tools, "Сменить раскладку текста", "convert");
        button(tools, "Отменить", "undo");
        hint(
            home,
            "Для обычных окон включите «Системный ввод через IBus» в настройках. В совместимом поле наберите ghbdtn и пробел.",
        );
        let lists = pages["lists"];
        let list = pack(lists, gtk_combo_box_text_new(), false);
        for &(key, name) in config::LISTS {
            add_choice(list, key, name)
        }
        select(list, "words");
        on(list, "changed", "list");
        let words = WordEditor::new(lists);
        let other_lists = pack(lists, gtk_box_new(1, 13), false);
        let usage = hint(other_lists, "");
        let items = pack(other_lists, gtk_combo_box_text_new(), false);
        on(items, "changed", "pick");
        let key = entry(row(other_lists, 0), "Имя или сокращение");
        let value = entry(row(other_lists, 0), "Значение");
        on(value, "activate", "put");
        let edit = row(other_lists, 8);
        mark(button(edit, "Сохранить", "put"), "primary", true);
        button(edit, "Новая запись", "new");
        button(edit, "Удалить", "remove");
        label(lists, "Быстрая настройка", "section", false);
        hint(
            lists,
            "Ctrl + Alt + Shift и J для исправления, K для отмены, L для смены языка. Уже заданные команды сохранят свои клавиши.",
        );
        button(row(lists, 0), "Добавить сочетания", "shortcuts");
        button(search, "Сбросить настройки поиска", "reset-search");
        hint(
            search,
            "Автовызов доступен в подключённом тексте только для чтения. Исключения поиска задаются в разделе «Правила и клавиши» и сохраняются при сбросе.",
        );
        let profile = pages["profile"];
        button(profile, "Проверить обновления", "updates");
        button(profile, "Поделиться приложением…", "share");
        label(profile, "Перенос настроек", "section", false);
        hint(
            profile,
            "Для экспорта укажите новый файл. Импорт заменит настройки и списки. Автозапуск, история и дневник не переносятся.",
        );
        let file = entry(row(profile, 0), "Полный путь к файлу JSON");
        let transfer = row(profile, 8);
        button(transfer, "Экспортировать", "export");
        button(transfer, "Импортировать", "import");
        gtk_widget_show_all(root);
        let v = Self {
            window,
            pause,
            status,
            notice,
            no_tray,
            ru,
            en,
            pair,
            sample,
            result,
            query,
            suggestion,
            recipient,
            list,
            words,
            other_lists,
            items,
            key,
            value,
            usage,
            file,
            stack,
            buttons,
            fields,
        };
        v.navigate("home");
        v
    }
    pub unsafe fn navigate(&self, name: &str) {
        gtk_stack_set_visible_child_name(self.stack, c(name).as_ptr());
        for &(key, b) in &self.buttons {
            mark(b, "selected", key == name);
        }
        if name == "search" {
            // Selecting the query would steal PRIMARY and clear the word
            // the user just selected in a read-only document on X11.
            gtk_entry_grab_focus_without_selecting(self.query)
        }
        if name == "home" {
            gtk_widget_grab_focus(self.sample)
        }
        if name == "lists" && selected(self.list) == "words" {
            gtk_entry_grab_focus_without_selecting(self.words.input)
        }
    }
    pub unsafe fn message(&self, s: &str) {
        set(self.notice, s);
        gtk_widget_set_tooltip_text(self.notice, c(s).as_ptr());
    }
    pub unsafe fn show(&self, page: &str) {
        present(self.window);
        self.navigate(page)
    }
    pub unsafe fn reload_list(&self, cfg: &Config) {
        quiet(|| {
            let list = selected(self.list);
            if list == "words" {
                gtk_widget_hide(self.other_lists);
                gtk_widget_show_all(self.words.panel);
                self.words.reload(cfg);
                return;
            }
            gtk_widget_hide(self.words.panel);
            gtk_widget_show_all(self.other_lists);
            let usage = match list.as_str() {
                "rules" => {
                    "Слово, prefix:начало или contains:часть. Действия — keep, switch и off."
                }
                "expansions" => "Введите сокращение и фразу для подстановки.",
                "hotkeys" => {
                    "Например, convert, undo, case, words или translit. Пример сочетания — <Control>j. Все действия перечислены в справке CLI."
                }
                "translit" => "Строчная русская буква и латинское сочетание. Например, щ и sch.",
                "search-exceptions" => {
                    "Имя программы без пути. Значение auto отключает автовызов, all также отключает команду поиска."
                }
                _ => {
                    "Имя программы, например xed или layout-switcher. all отключает обработку, auto отключает автоматику."
                }
            };
            set(self.usage, usage);
            let old = selected(self.items);
            gtk_combo_box_text_remove_all(self.items);
            add_choice(self.items, "", "Новая запись");
            if let Some(map) = cfg.lists.get(&list) {
                for k in map.keys() {
                    add_choice(self.items, k, k)
                }
            }
            select(self.items, "");
            if !old.is_empty() {
                select(self.items, &old)
            }
            self.pick(cfg);
        })
    }
    pub unsafe fn pick(&self, cfg: &Config) {
        let key = selected(self.items);
        write(self.key, &key);
        let value = cfg
            .lists
            .get(&selected(self.list))
            .and_then(|m| m.get(&key))
            .map_or("", String::as_str);
        write(self.value, value);
    }
    pub unsafe fn field(&self, key: &str) -> String {
        let &(_, kind, w) = self.fields.iter().find(|f| f.0 == key).unwrap();
        match kind {
            "bool" => (gtk_switch_get_active(w) != 0).to_string(),
            "number" | "text" => read(w),
            _ => selected(w),
        }
    }
    pub unsafe fn populate(&self, cfg: &Config, prev: Option<&Config>) {
        quiet(|| {
            for &(key, kind, w) in &self.fields {
                if key == "diary-on-copy" {
                    gtk_widget_set_sensitive(w, cfg.enabled("diary").into());
                } else if key == "notify-corrections" {
                    gtk_widget_set_sensitive(w, cfg.enabled("notifications").into());
                }
                if prev.is_some_and(|p| p.get(key) == cfg.get(key)) {
                    continue;
                }
                match kind {
                    "bool" => gtk_switch_set_active(w, cfg.enabled(key).into()),
                    "number" | "text" => write(w, cfg.get(key)),
                    _ => select(w, cfg.get(key)),
                }
            }
            let name = selected(self.list);
            if prev.is_none_or(|p| p.lists.get(&name) != cfg.lists.get(&name)) {
                self.reload_list(cfg)
            } else if name == "words" {
                self.words.preview(cfg);
            }
        });
    }
}

unsafe fn present(window: P) {
    // A request from CLI or another editor has no GTK event timestamp.
    // On X11 use the server clock, provided the required event mask is set.
    gtk_widget_realize(window);
    let win = gtk_widget_get_window(window);
    if !win.is_null()
        && g_type_check_instance_is_a(gdk_display_get_default(), gdk_x11_display_get_type()) != 0
        && gdk_window_get_events(win) & (1 << 16) != 0
    {
        gtk_window_present_with_time(window, gdk_x11_get_server_time(win));
    } else {
        gtk_window_present(window);
    }
}

// Give the WM the activation request once the formerly hidden window has
// actually been mapped. An editor may still have the focus during show().
unsafe extern "C" fn mapped(window: P, _event: P, _data: P) -> i32 {
    if gtk_widget_get_mapped(window) != 0
        && g_type_check_instance_is_a(gdk_display_get_default(), gdk_x11_display_get_type()) != 0
    {
        present(window);
    }
    0
}
