//! An editor-local picker. A template is plain text, never a command.
use super::*;

#[link(name = "libgtk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gtk_editable_get_position(entry: P) -> i32;
    fn gtk_entry_set_input_purpose(entry: P, purpose: i32);
}

pub(in crate::editor) unsafe fn templates(
    view: P,
    ed: *mut Editor,
    action: &str,
    epoch: &str,
    cfg: &Rc<Config>,
) {
    let target = Target::new(view, ed, epoch, cfg);
    if target.check().is_err() {
        return;
    }
    let Some(win) = target.win else { return };
    let (cursor, start, end) = target.marks;
    let old = if start == end {
        String::new()
    } else {
        let Some(value) = selection(&target) else {
            return;
        };
        value
    };
    let title = text(gtk_window_get_title(win));
    let mut watch = diary_copy::SelectionWatch::new(target.buf);
    watch.during_dialog(view);
    if action == "expansion-add" {
        if old.is_empty() || old.chars().any(char::is_control) {
            tip(view, "Выделите одну строку до 1024 символов.");
            return;
        }
        let dialog = Dialog::new(
            &target,
            "Новый шаблон",
            "Щёлкните в тексте, чтобы задать позицию курсора после вставки. Шаблон хранится в настройках без шифрования. Не добавляйте секреты.",
            Some("Сохранить"),
        );
        label(dialog.body, "Сокращение", "", false);
        let key = crate::gtk::entry(dialog.body, "Например, отв");
        label(dialog.body, "Текст шаблона", "", false);
        let body = crate::gtk::entry(dialog.body, "Текст из выделения");
        // These are template controls, never editor input targets.
        gtk_entry_set_input_purpose(key, 1);
        gtk_entry_set_input_purpose(body, 1);
        write(body, &old);
        gtk_editable_set_position(body, -1);
        gtk_widget_grab_focus(key);
        if dialog.run() != ACCEPT {
            return;
        }
        if !watch.unchanged()
            || !current(&target, &title, &dialog)
            || !same_revision(&target)
            || selection(&target).as_ref() != Some(&old)
        {
            drop(dialog);
            if gtk_widget_get_toplevel(view) == win {
                tip(view, "Шаблон не сохранён. Проверьте выделение и повторите.");
            }
            return;
        }
        let key = read(key);
        let mut value = read(body);
        let offset = gtk_editable_get_position(body).max(0) as usize;
        if !value.contains(actions::CURSOR)
            && let Some((i, _)) = value.char_indices().nth(offset)
        {
            value.insert_str(i, actions::CURSOR);
        }
        let result = if key.is_empty()
            || key.chars().count() > 128
            || key.chars().any(char::is_whitespace)
            || value.chars().any(char::is_control)
            || value.matches(actions::CURSOR).count() > 1
            || value == actions::CURSOR
            || !(1..=1024).contains(&actions::template(&value).0.chars().count())
        {
            Err(
                "Укажите сокращение без пробелов и непустую строку с одной позицией курсора."
                    .into(),
            )
        } else {
            config::add_template(cfg, &key, &value)
        };
        drop(dialog);
        match result {
            Err(message) => tip(view, &message),
            Ok(()) if cfg.enabled("expansion-hints") => tip(view, "Шаблон сохранён"),
            Ok(()) => {}
        }
        return;
    }
    let Some(list) = cfg.lists.get("expansions").filter(|list| !list.is_empty()) else {
        tip(view, "Добавьте шаблоны в список «Автозамены».");
        return;
    };
    let dialog = Dialog::new(
        &target,
        "Вставить шаблон",
        "Выберите сокращение. Вертикальная черта показывает позицию курсора.",
        Some("Вставить"),
    );
    let choices = pack(dialog.body, gtk_combo_box_text_new(), false);
    for (key, value) in list {
        let brief: String = value
            .replace(actions::CURSOR, "│")
            .chars()
            .take(44)
            .collect();
        let short: String = key.chars().take(20).collect();
        add_choice(choices, key, &format!("{short}   ·   {brief}"));
    }
    if let Some(first) = list.keys().next() {
        select(choices, first);
    }
    if dialog.run() != ACCEPT
        || !watch.unchanged()
        || !current(&target, &title, &dialog)
        || !same_revision(&target)
    {
        return;
    }
    let Some(value) = list.get(&selected(choices)) else {
        return;
    };
    let (new, caret) = actions::template(value);
    let len = new.chars().count() as i32;
    if !(1..=1024).contains(&len) {
        return;
    }
    let pending = Insert {
        view,
        win,
        buf: target.buf,
        title,
        watch,
        marks: target.marks,
        epoch: epoch.to_owned(),
        cfg: cfg.clone(),
        old,
        new,
        caret: caret.unwrap_or(len),
        selection: (start != end).then_some(cursor == start),
        attempts: 20,
    };
    // Let GTK restore focus naturally. Do not steal it from another window.
    drop(dialog);
    g_timeout_add(16, commit, Box::into_raw(Box::new(pending)).cast());
}

struct Insert {
    view: P,
    win: P,
    buf: P,
    title: String,
    watch: diary_copy::SelectionWatch,
    marks: (i32, i32, i32),
    epoch: String,
    cfg: Rc<Config>,
    old: String,
    new: String,
    caret: i32,
    selection: Option<bool>,
    attempts: u8,
}

unsafe extern "C" fn commit(data: P) -> i32 {
    let mut p = Box::from_raw(data.cast::<Insert>());
    if !p.watch.unchanged()
        || gtk_widget_get_toplevel(p.view) != p.win
        || gtk_window_get_focus(p.win) != p.view
        || text(gtk_window_get_title(p.win)) != p.title
    {
        return 0;
    }
    if !allowed(p.view) || window(p.view) != Some(p.win) {
        if p.attempts == 0 {
            return 0;
        }
        p.attempts -= 1;
        let _ = Box::into_raw(p);
        return 1;
    }
    let ed = g_object_get_data(p.view, c"layout-switcher-state".as_ptr()).cast::<Editor>();
    if ed.is_null() || online().as_deref() != Some(&p.epoch) {
        return 0;
    }
    let t = Target::new(p.view, ed, &p.epoch, &p.cfg);
    if t.buf != p.buf || t.marks != p.marks || !same_revision(&t) || t.exclusion == Some("all") {
        return 0;
    }
    (*ed).epoch = p.epoch.clone();
    let start = p.marks.1;
    let offset = start + p.new.chars().count() as i32;
    if t.replace(start, &p.old, &p.new, None, start + p.caret - offset)
        .is_ok()
    {
        (*ed).undo = Some(Undo {
            buffer: t.buf,
            old: p.old,
            new: p.new,
            offset,
            tail: 0,
            selection: None,
            lang: None,
            learn: false,
            early: false,
            template: Some((start + p.caret, p.selection)),
        });
        ipc::event("expand");
        if t.cfg.enabled("expansion-hints") {
            tip(p.view, "Шаблон вставлен");
        }
    }
    0
}
