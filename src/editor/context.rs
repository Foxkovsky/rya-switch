//! Operations local to the focused GTK 3 text view. No global bindings.
use super::*;
use crate::transform;
#[link(name = "libgtk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gtk_widget_get_toplevel(w: P) -> P;
    fn gtk_window_get_type() -> usize;
    fn gtk_window_get_title(w: P) -> *const c_char;
    fn gtk_window_is_active(w: P) -> i32;
    fn gtk_window_is_maximized(w: P) -> i32;
    fn gtk_window_maximize(w: P);
    fn gtk_window_unmaximize(w: P);
    fn gtk_window_iconify(w: P);
    fn gtk_window_get_application(w: P) -> P;
    fn gtk_text_buffer_get_insert(buf: P) -> P;
    fn gtk_text_buffer_get_iter_at_mark(buf: P, i: *mut Iter, m: P);
    fn gtk_text_buffer_get_iter_at_offset(buf: P, i: *mut Iter, n: i32);
    fn gtk_text_buffer_select_range(buf: P, i: *const Iter, b: *const Iter);
    fn gtk_text_buffer_place_cursor(buf: P, i: *const Iter);
    fn gtk_popover_new(w: P) -> P;
    fn gtk_popover_set_modal(w: P, b: i32);
    fn gtk_widget_destroy(w: P);
    fn gtk_clipboard_get_for_display(d: P, atom: P) -> P;
    fn gtk_clipboard_wait_for_text(clipboard: P) -> *mut c_char;
    fn gtk_clipboard_set_text(clipboard: P, raw: *const c_char, len: i32);
    fn gtk_text_buffer_insert_at_cursor(buf: P, raw: *const c_char, len: i32);
    fn gtk_text_buffer_delete_selection(buf: P, interactive: i32, editable: i32) -> i32;
}
#[link(name = "libgio-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_application_get_application_id(a: P) -> *const c_char;
}
#[link(name = "libgobject-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_object_ref_sink(o: P) -> P;
    fn g_object_ref(o: P) -> P;
    fn g_signal_handler_disconnect(o: P, handler: u64);
}
#[link(name = "libgdk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gdk_atom_intern_static_string(name: *const c_char) -> P;
}

unsafe fn window(view: P) -> Option<P> {
    let w = gtk_widget_get_toplevel(view);
    (!w.is_null()
        && g_type_check_instance_is_a(w, gtk_window_get_type()) != 0
        && gtk_window_is_active(w) != 0)
        .then_some(w)
}
pub(super) unsafe fn window_command(view: P, action: &str) -> i32 {
    let Some(w) = window(view) else { return 0 };
    match action {
        "minimize" => gtk_window_iconify(w),
        "maximize" if gtk_window_is_maximized(w) != 0 => gtk_window_unmaximize(w),
        "maximize" => gtk_window_maximize(w),
        _ => return 0,
    }
    1
}
pub(super) unsafe fn excluded(view: P, cfg: &Config, list: &str) -> Option<&'static str> {
    let items = cfg.lists.get(list)?;
    let app = std::env::var("LAYOUT_SWITCHER_EDITOR").ok()?;
    let mut matched = None;
    for (key, mode) in items {
        let applies = if let Some(part) = key.strip_prefix("title:") {
            !part.is_empty()
                && window(view).is_some_and(|w| text(gtk_window_get_title(w)).contains(part))
        } else if let Some(id) = key.strip_prefix("id:") {
            window(view).is_some_and(|w| {
                let app = gtk_window_get_application(w);
                !app.is_null() && text(g_application_get_application_id(app)) == id
            })
        } else if let Some(dir) = key.strip_prefix("dir:") {
            std::env::current_exe().is_ok_and(|p| p.starts_with(dir))
        } else if key.starts_with('/') {
            std::env::current_exe().is_ok_and(|p| p == std::path::Path::new(key))
        } else {
            key == &app
        };
        if applies {
            if mode == "all" {
                return Some("all");
            }
            matched = Some("auto");
        }
    }
    matched
}
pub(super) unsafe fn cursor(buf: P) -> i32 {
    let mut i = Iter::default();
    gtk_text_buffer_get_iter_at_mark(buf, &mut i, gtk_text_buffer_get_insert(buf));
    gtk_text_iter_get_offset(&i)
}
pub(super) unsafe fn position(buf: P, start: i32, end: i32, selection: Option<bool>, tail: i32) {
    let (mut a, mut b) = (Iter::default(), Iter::default());
    gtk_text_buffer_get_iter_at_offset(buf, &mut b, end + tail);
    if let Some(reverse) = selection {
        gtk_text_buffer_get_iter_at_offset(buf, &mut a, start);
        if reverse {
            gtk_text_buffer_select_range(buf, &a, &b)
        } else {
            gtk_text_buffer_select_range(buf, &b, &a)
        }
    } else {
        gtk_text_buffer_place_cursor(buf, &b)
    }
}

pub(super) unsafe fn tip(view: P, message: &str) {
    unsafe extern "C" fn close(o: P) -> i32 {
        gtk_widget_destroy(o);
        g_object_unref(o);
        0
    }
    let bubble = g_object_ref_sink(gtk_popover_new(view));
    gtk_popover_set_modal(bubble, 0);
    gtk_container_add(bubble, gtk_label_new(c(message).as_ptr()));
    gtk_widget_show_all(bubble);
    g_timeout_add(3500, close, bubble);
}

pub(super) fn source(s: &str) -> &'static str {
    if s.chars()
        .find(|c| c.is_alphabetic())
        .is_some_and(|c| c.is_ascii())
    {
        "EN"
    } else {
        "RU"
    }
}

pub(super) unsafe fn clipboard(view: P, ed: *mut Editor, action: &str, epoch: &str) -> i32 {
    // An explicit shortcut is the only route to CLIPBOARD. GTK can run a
    // nested event loop waiting for its owner. Validate the target again.
    let buf = gtk_text_view_get_buffer(view);
    unsafe extern "C" fn changed(_: P, flag: P) {
        (*flag.cast::<std::cell::Cell<bool>>()).set(true)
    }
    let dirty = std::cell::Cell::new(false);
    let bounds = || {
        let (mut a, mut z) = (Iter::default(), Iter::default());
        gtk_text_buffer_get_selection_bounds(buf, &mut a, &mut z);
        (
            cursor(buf),
            gtk_text_iter_get_offset(&a),
            gtk_text_iter_get_offset(&z),
        )
    };
    let initial = bounds();
    g_object_ref(buf);
    let handler = g_signal_connect_data(
        buf,
        c"changed".as_ptr(),
        changed as *const (),
        std::ptr::from_ref(&dirty).cast_mut().cast(),
        std::ptr::null(),
        0,
    );
    let board = gtk_clipboard_get_for_display(
        gdk_display_get_default(),
        gdk_atom_intern_static_string(c"CLIPBOARD".as_ptr()),
    );
    let raw = gtk_clipboard_wait_for_text(board);
    g_signal_handler_disconnect(buf, handler);
    g_object_unref(buf);
    if raw.is_null() {
        return 1;
    }
    let value = text(raw);
    g_free(raw.cast());
    let Some(cfg) = preferences() else { return 1 };
    if dirty.get()
        || (*ed).epoch != epoch
        || value.is_empty()
        || value.len() > 1_048_576
        || !allowed(view)
        || buf != gtk_text_view_get_buffer(view)
        || bounds() != initial
        || online().as_deref() != Some(epoch)
        || excluded(view, &cfg, "exceptions") == Some("all")
    {
        return 1;
    }
    if action == "paste-plain" {
        let (mut a, mut z) = (Iter::default(), Iter::default());
        let selected = gtk_text_buffer_get_selection_bounds(buf, &mut a, &mut z) != 0;
        if gtk_text_view_get_editable(view) == 0
            || !editable(&a, &z)
            || selected && selected_text(buf, &a, &z).is_none()
        {
            return 1;
        }
        gtk_text_buffer_begin_user_action(buf);
        gtk_text_buffer_delete_selection(buf, 1, 1);
        gtk_text_buffer_insert_at_cursor(buf, value.as_ptr().cast(), value.len() as i32);
        gtk_text_buffer_end_user_action(buf);
    } else {
        let out = if action == "copy-convert" {
            actions::preview(&cfg, &value, source(&value), true).0
        } else {
            transform::translit(&cfg, &value, source(&value))
        };
        if out != value {
            gtk_clipboard_set_text(board, out.as_ptr().cast(), out.len() as i32);
        }
    }
    1
}
