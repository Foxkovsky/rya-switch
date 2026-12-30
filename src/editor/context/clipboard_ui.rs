//! Explicit, editor-local clipboard actions. Never put private text in a
//! window title, notification, log, process argument or service event.
use super::*;
use crate::records;
mod templates;
pub(in crate::editor) use templates::templates;

#[link(name = "libgtk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gtk_dialog_new() -> P;
    fn gtk_dialog_get_content_area(dialog: P) -> P;
    fn gtk_dialog_add_button(dialog: P, label: *const c_char, response: i32) -> P;
    fn gtk_dialog_run(dialog: P) -> i32;
    fn gtk_dialog_set_default_response(dialog: P, response: i32);
    fn gtk_window_set_transient_for(dialog: P, parent: P);
    fn gtk_window_set_destroy_with_parent(dialog: P, value: i32);
    fn gtk_window_get_focus(window: P) -> P;
    fn gtk_box_set_spacing(container: P, gap: i32);
    fn gtk_label_set_line_wrap_mode(label: P, mode: i32);
    fn gtk_list_box_new() -> P;
    fn gtk_list_box_get_row_at_index(list: P, index: i32) -> P;
    fn gtk_list_box_select_row(list: P, row: P);
    fn gtk_list_box_get_selected_row(list: P) -> P;
    fn gtk_list_box_row_get_index(row: P) -> i32;
}

const CANCEL: i32 = -6;
const ACCEPT: i32 = -3;
const CLEAR: i32 = 1;

pub(super) struct Dialog {
    widget: P,
    body: P,
}

impl Dialog {
    unsafe fn new(target: &Target, title: &str, message: &str, accept: Option<&str>) -> Self {
        let widget = g_object_ref_sink(gtk_dialog_new());
        crate::brand::dialog_icon(widget);
        gtk_window_set_transient_for(widget, gtk_widget_get_toplevel(target.view));
        gtk_window_set_destroy_with_parent(widget, 1);
        gtk_window_set_title(widget, c(title).as_ptr());
        let body = gtk_dialog_get_content_area(widget);
        gtk_container_set_border_width(body, 16);
        gtk_box_set_spacing(body, 10);
        let heading = hint(body, message);
        gtk_label_set_line_wrap_mode(heading, 2); // PANGO_WRAP_WORD_CHAR
        let close = if accept.is_some() {
            "Отмена"
        } else {
            "Закрыть"
        };
        gtk_dialog_add_button(widget, c(close).as_ptr(), CANCEL);
        if let Some(label) = accept {
            gtk_dialog_add_button(widget, c(label).as_ptr(), ACCEPT);
        }
        gtk_dialog_set_default_response(widget, CANCEL);
        Self { widget, body }
    }

    unsafe fn run(&self) -> i32 {
        gtk_widget_show_all(self.widget);
        gtk_dialog_run(self.widget)
    }
}

impl Drop for Dialog {
    fn drop(&mut self) {
        // The extra reference keeps the dialog alive through gtk_dialog_run,
        // even if the editor destroys its parent in the nested event loop.
        unsafe {
            gtk_widget_destroy(self.widget);
            g_object_unref(self.widget);
        }
    }
}

pub(super) unsafe fn preview(target: &Target, value: &str) {
    let mut chars = value.chars();
    let mut visible: String = chars.by_ref().take(1024).collect();
    if chars.next().is_some() {
        visible.push_str("…\n\nВ буфере находится полный текст.");
    }
    let dialog = Dialog::new(
        target,
        "Результат преобразования",
        "Скопировано в буфер обмена",
        None,
    );
    let scroll = pack(
        dialog.body,
        gtk_scrolled_window_new(ptr::null_mut(), ptr::null_mut()),
        true,
    );
    let text = gtk_label_new(c(&visible).as_ptr());
    gtk_label_set_line_wrap(text, 1);
    gtk_label_set_line_wrap_mode(text, 2);
    gtk_label_set_xalign(text, 0.);
    gtk_container_add(scroll, text);
    gtk_window_set_default_size(dialog.widget, 440, 220);
    dialog.run();
}

pub(super) unsafe fn selection(target: &Target) -> Option<String> {
    let (mut a, mut z) = (Iter::default(), Iter::default());
    if gtk_text_buffer_get_selection_bounds(target.buf, &mut a, &mut z) == 0 || !editable(&a, &z) {
        return None;
    }
    selected_text(target.buf, &a, &z)
}

// A modal dialog intentionally takes keyboard focus. Check its active state,
// the original window's selected widget and the session epoch before acting.
unsafe fn current(target: &Target, title: &str, dialog: &Dialog) -> bool {
    let Some(win) = target.win else { return false };
    let view = target.view;
    gtk_window_is_active(dialog.widget) != 0
        && gtk_widget_get_toplevel(view) == win
        && gtk_window_get_focus(win) == view
        && text(gtk_window_get_title(win)) == title
        && gtk_text_view_get_buffer(view) == target.buf
        && gtk_text_view_get_editable(view) != 0
        && gtk_text_view_get_input_purpose(view) == 0
        && gtk_text_view_get_input_hints(view) & (1 << 11) == 0
        && bounds(target.buf) == target.marks
        && preferences().as_deref() == Some(target.cfg)
        && online().as_deref() == Some(target.epoch)
}

unsafe fn pick(target: &Target, title: &str, mode: &str) -> Result<(), String> {
    let snapshot = records::history_snapshot(target.cfg.enabled("history-persist"))?;
    let rows = snapshot.lines()?;
    let count = rows.len();
    if count == 0 {
        return Err("История пуста. Выделите текст и добавьте его в историю.".into());
    }
    if target.check().is_err() {
        return Ok(());
    }
    let dialog = Dialog::new(
        target,
        "История буфера",
        &format!("{mode} · {count} из 30\nПоследние записи сверху."),
        Some("Скопировать"),
    );
    gtk_window_set_default_size(dialog.widget, 490, 360);
    gtk_dialog_add_button(dialog.widget, c"Очистить…".as_ptr(), CLEAR);
    let scroll = pack(
        dialog.body,
        gtk_scrolled_window_new(ptr::null_mut(), ptr::null_mut()),
        true,
    );
    let list = gtk_list_box_new();
    gtk_container_add(scroll, list);
    for (i, line) in rows.iter().enumerate() {
        let mut chars = line.chars();
        let mut excerpt: String = chars.by_ref().take(120).collect();
        if chars.next().is_some() {
            excerpt.push('…');
        }
        let row = gtk_box_new(0, 0);
        gtk_container_set_border_width(row, 8);
        let text = label(row, &format!("{}. {excerpt}", i + 1), "", true);
        gtk_label_set_line_wrap(text, 1);
        gtk_label_set_line_wrap_mode(text, 2);
        gtk_container_add(list, row);
    }
    let first = gtk_list_box_get_row_at_index(list, 0);
    gtk_list_box_select_row(list, first);
    gtk_widget_grab_focus(first);
    let response = dialog.run();
    if !matches!(response, ACCEPT | CLEAR) || !current(target, title, &dialog) {
        return Ok(());
    }
    if response == CLEAR {
        drop(dialog);
        let confirm = Dialog::new(
            target,
            "Очистка истории",
            "Удалить все записи истории из памяти и с диска? Дневник сохранится.",
            Some("Удалить"),
        );
        if confirm.run() == ACCEPT && current(target, title, &confirm) {
            records::clear_history(&snapshot)?;
        }
        return Ok(());
    }
    let row = gtk_list_box_get_selected_row(list);
    if !row.is_null() {
        let n = gtk_list_box_row_get_index(row) as usize;
        if let Some(line) = rows.get(n) {
            snapshot.check()?;
            if !current(target, title, &dialog) {
                return Err("История изменилась. Откройте список заново.".into());
            }
            let board = gtk_clipboard_get_for_display(
                gdk_display_get_default(),
                gdk_atom_intern_static_string(c"CLIPBOARD".as_ptr()),
            );
            gtk_clipboard_set_text(board, line.as_ptr().cast(), line.len() as i32);
        }
    }
    Ok(())
}

pub(super) unsafe fn history(target: &Target, action: &str) {
    if !target.cfg.enabled("history") {
        tip(
            target.view,
            "Включите историю буфера в настройках приватности.",
        );
        return;
    }
    let Some(win) = target.win else { return };
    let title = text(gtk_window_get_title(win));
    let mode = if target.cfg.enabled("history-persist") {
        "Хранение на диске"
    } else {
        "До выхода из программы"
    };
    let result = if action == "history-add" {
        let Some(value) = selection(target) else {
            tip(target.view, "Выделите видимую строку до 1024 символов.");
            return;
        };
        let dialog = Dialog::new(
            target,
            "Добавить выделение в историю?",
            &format!(
                "{mode}. Сохраните только выделенный фрагмент. Не добавляйте пароли и другие секреты."
            ),
            Some("Добавить"),
        );
        if dialog.run() != ACCEPT
            || !current(target, &title, &dialog)
            || selection(target).as_deref() != Some(&value)
        {
            return;
        }
        records::add_history_selection(&value, target.cfg.enabled("history-persist")).map(|_| ())
    } else {
        pick(target, &title, mode)
    };
    if let Err(message) = result
        && gtk_widget_get_toplevel(target.view) == win
    {
        tip(target.view, &message);
    }
}

// An opaque value attached to the top-level widget, never its title, PID or address.
pub(super) unsafe fn group(win: P) -> u64 {
    unsafe extern "C" fn free(raw: P) {
        drop(Box::from_raw(raw.cast::<u64>()));
    }
    let key = c"layout-switcher-window-group".as_ptr();
    let ptr = g_object_get_data(win, key);
    if !ptr.is_null() {
        return *ptr.cast::<u64>();
    }
    let id =
        std::hash::BuildHasher::hash_one(&std::collections::hash_map::RandomState::new(), 0u64);
    g_object_set_data_full(win, key, Box::into_raw(Box::new(id)).cast(), free);
    id
}

pub(super) fn meets_threshold(cfg: &Config, value: &str) -> bool {
    let n = cfg
        .get("diary-words")
        .parse::<usize>()
        .unwrap_or(usize::MAX);
    !value.chars().any(char::is_control)
        && value
            .split_whitespace()
            .filter(|w| w.chars().any(char::is_alphanumeric))
            .count()
            >= n
}

// A disable followed by a re-enable restores the same option values, but
// an atomic profile save invalidates the previously cached Config instance.
pub(super) fn same_revision(target: &Target) -> bool {
    preferences().is_some_and(|cfg| ptr::eq(cfg.as_ref(), target.cfg))
}

pub(super) unsafe fn confirm_diary(
    target: &Target,
    title: &str,
    value: &str,
    still_valid: impl FnOnce() -> bool,
) -> Option<Dialog> {
    let win = target.win?;
    let original = text(gtk_window_get_title(win));
    let mut watch = diary_copy::SelectionWatch::new(target.buf);
    watch.during_dialog(target.view);
    let dialog = Dialog::new(
        target,
        title,
        &format!(
            "Сохранить выделенный текст на этом компьютере? Срок хранения — {} дн. Не добавляйте пароли и другие секреты.",
            target.cfg.get("diary-days")
        ),
        Some("Добавить"),
    );
    (dialog.run() == ACCEPT
        && watch.unchanged()
        && current(target, &original, &dialog)
        && same_revision(target)
        && still_valid()
        && watch.unchanged()
        && current(target, &original, &dialog)
        && same_revision(target)
        && selection(target).as_deref() == Some(value))
    .then_some(dialog)
}

pub(super) unsafe fn diary(target: &Target) {
    if !target.cfg.enabled("diary") {
        tip(
            target.view,
            "Сначала включите дневник в разделе «Приватность».",
        );
        return;
    }
    let Some(win) = target.win else { return };
    let Some(value) = selection(target) else {
        tip(target.view, "Выделите одну строку до 1024 символов.");
        return;
    };
    if !meets_threshold(target.cfg, &value) {
        let n = target.cfg.get("diary-words");
        tip(
            target.view,
            &format!("Выделите одну строку. Минимум слов — {n}."),
        );
        return;
    }
    let Some(dialog) = confirm_diary(target, "Добавить выделение в дневник?", &value, || true)
    else {
        return;
    };
    let result = records::add_diary_copy(&value, group(win), false, target.cfg, &|| {
        same_revision(target)
    });
    drop(dialog);
    if gtk_widget_get_toplevel(target.view) == win {
        tip(
            target.view,
            if let Err(e) = &result {
                e
            } else {
                "Выделение добавлено в дневник."
            },
        );
    }
}
