//! Operations local to the focused GTK 3 text view. No global bindings.
use super::*;
use crate::transform;
mod clipboard_ui;
pub(super) use clipboard_ui::templates;
pub(super) mod diary_copy;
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
    pub(super) fn gtk_text_buffer_get_insert(buf: P) -> P;
    fn gtk_text_buffer_get_char_count(buf: P) -> i32;
    pub(super) fn gtk_text_buffer_get_iter_at_mark(buf: P, i: *mut Iter, m: P);
    pub(super) fn gtk_text_buffer_get_iter_at_offset(buf: P, i: *mut Iter, n: i32);
    fn gtk_text_buffer_select_range(buf: P, i: *const Iter, b: *const Iter);
    fn gtk_text_buffer_place_cursor(buf: P, i: *const Iter);
    fn gtk_popover_new(w: P) -> P;
    fn gtk_popover_set_modal(w: P, b: i32);
    fn gtk_widget_destroy(w: P);
    fn gtk_clipboard_get_for_display(d: P, atom: P) -> P;
    fn gtk_clipboard_wait_for_text(clipboard: P) -> *mut c_char;
    fn gtk_clipboard_wait_is_target_available(clipboard: P, target: P) -> i32;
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
    pub(super) fn g_object_ref(o: P) -> P;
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

pub(super) unsafe fn bounds(buf: P) -> (i32, i32, i32) {
    let (mut a, mut z) = (Iter::default(), Iter::default());
    gtk_text_buffer_get_selection_bounds(buf, &mut a, &mut z);
    (
        cursor(buf),
        gtk_text_iter_get_offset(&a),
        gtk_text_iter_get_offset(&z),
    )
}

// Keep the original buffer alive even when a nested GTK handler replaces it.
// The synchronous signal handler is disconnected before its stack data expires.
unsafe fn observe<T>(buf: P, operation: impl FnOnce() -> T) -> (T, bool) {
    unsafe extern "C" fn changed(_: P, flag: P) {
        (*flag.cast::<std::cell::Cell<bool>>()).set(true)
    }
    let dirty = std::cell::Cell::new(false);
    g_object_ref(buf);
    let handler = g_signal_connect_data(
        buf,
        c"changed".as_ptr(),
        changed as *const (),
        std::ptr::from_ref(&dirty).cast_mut().cast(),
        std::ptr::null(),
        0,
    );
    let result = operation();
    g_signal_handler_disconnect(buf, handler);
    g_object_unref(buf);
    (result, dirty.get())
}

pub(super) enum Interrupted {
    // Let GTK handle a normal delimiter if it still has its original destination.
    Disabled,
    // GTK's default handler must not overwrite a new selection or buffer either.
    Redirected,
}

pub(super) struct Target<'a> {
    view: P,
    buf: P,
    ed: *mut Editor,
    epoch: &'a str,
    cfg: &'a Config,
    win: Option<P>,
    marks: (i32, i32, i32),
    exclusion: Option<&'static str>,
}

impl<'a> Target<'a> {
    pub(super) unsafe fn new(view: P, ed: *mut Editor, epoch: &'a str, cfg: &'a Config) -> Self {
        let buf = gtk_text_view_get_buffer(view);
        Self {
            view,
            buf,
            ed,
            epoch,
            cfg,
            win: window(view),
            marks: bounds(buf),
            exclusion: excluded(view, cfg, "exceptions"),
        }
    }

    unsafe fn same_destination(&self, marks: (i32, i32, i32)) -> bool {
        self.win.is_some()
            && window(self.view) == self.win
            && gtk_widget_has_focus(self.view) != 0
            && gtk_text_view_get_buffer(self.view) == self.buf
            && gtk_text_view_get_editable(self.view) != 0
            && bounds(self.buf) == marks
    }

    unsafe fn check(&self) -> Result<(), Interrupted> {
        if !self.same_destination(self.marks) {
            return Err(Interrupted::Redirected);
        }
        if !allowed(self.view)
            || (*self.ed).epoch != self.epoch
            || preferences().as_deref() != Some(self.cfg)
            || excluded(self.view, self.cfg, "exceptions") != self.exclusion
            || online().as_deref() != Some(self.epoch)
        {
            return Err(Interrupted::Disabled);
        }
        Ok(())
    }

    unsafe fn write(&self, commit: impl FnOnce(P) -> bool) -> Result<(), Interrupted> {
        // begin-user-action emits signals synchronously. An editor can move
        // focus, change the text or detach its last reference to the buffer.
        // Balance the action on that same buffer even when validation fails.
        let buf = g_object_ref(self.buf);
        let (_, dirty) = observe(buf, || gtk_text_buffer_begin_user_action(buf));
        let result = if dirty {
            Err(Interrupted::Redirected)
        } else {
            self.check()
                .and_then(|()| commit(buf).then_some(()).ok_or(Interrupted::Redirected))
        };
        // The editor can also redirect input when closing the action. Keep
        // committed text, but consume the delimiter and skip undo and switching
        // if it would now affect a different field, selection or cursor.
        let marks = bounds(buf);
        let (_, edited) = observe(buf, || gtk_text_buffer_end_user_action(buf));
        let redirected = edited
            || !self.same_destination(marks)
            || (result.is_ok() && (!allowed(self.view) || (*self.ed).epoch != self.epoch));
        g_object_unref(buf);
        if redirected {
            Err(Interrupted::Redirected)
        } else {
            result
        }
    }

    pub(super) unsafe fn replace(
        &self,
        start: i32,
        old: &str,
        new: &str,
        selection: Option<bool>,
        tail: i32,
    ) -> Result<(), Interrupted> {
        self.write(|buf| {
            // Iterators obtained before the signal may be invalid, even if
            // another handler put the cursor back in exactly the same place.
            let (mut a, mut z) = (Iter::default(), Iter::default());
            gtk_text_buffer_get_iter_at_offset(buf, &mut a, start);
            gtk_text_buffer_get_iter_at_offset(buf, &mut z, start + old.chars().count() as i32);
            if !editable(&a, &z)
                || (!old.is_empty() && selected_text(buf, &a, &z).as_deref() != Some(old))
            {
                return false;
            }
            // A delete-range handler can veto GTK's default deletion.
            let remaining = gtk_text_buffer_get_char_count(buf) - old.chars().count() as i32;
            if !old.is_empty() {
                gtk_text_buffer_delete(buf, &mut a, &mut z);
            }
            if gtk_text_buffer_get_char_count(buf) != remaining {
                return false;
            }
            gtk_text_buffer_get_iter_at_offset(buf, &mut a, start);
            gtk_text_buffer_insert(buf, &mut a, new.as_ptr().cast(), new.len() as i32);
            let inserted = new.chars().count() as i32;
            if gtk_text_buffer_get_char_count(buf) != remaining + inserted {
                return false;
            }
            position(buf, start, start + inserted, selection, tail);
            true
        })
    }
}

pub(super) unsafe fn clipboard(
    view: P,
    ed: *mut Editor,
    action: &str,
    epoch: &str,
    cfg: &Config,
) -> i32 {
    // An explicit shortcut is the only route to CLIPBOARD. GTK can run a
    // nested event loop waiting for its owner. Validate the target again.
    let target = Target::new(view, ed, epoch, cfg);
    if action == "diary-add" {
        clipboard_ui::diary(&target);
        return 1;
    }
    if action == "diary-clipboard" {
        diary_copy::manual(&target);
        return 1;
    }
    if action == "history-add" || action == "history-pick" {
        clipboard_ui::history(&target, action);
        return 1;
    }
    let board = gtk_clipboard_get_for_display(
        gdk_display_get_default(),
        gdk_atom_intern_static_string(c"CLIPBOARD".as_ptr()),
    );
    // The owner can change during a nested request. Never overwrite the
    // replacement, and leave explicitly password-marked content alone.
    unsafe extern "C" fn owner_changed(_: P, _: P, flag: P) {
        (*flag.cast::<std::cell::Cell<bool>>()).set(true);
    }
    let replaced = std::cell::Cell::new(false);
    let signal = g_signal_connect_data(
        board,
        c"owner-change".as_ptr(),
        owner_changed as *const (),
        std::ptr::from_ref(&replaced).cast_mut().cast(),
        ptr::null(),
        0,
    );
    let (raw, dirty) = observe(target.buf, || {
        let private = gdk_atom_intern_static_string(c"x-kde-passwordManagerHint".as_ptr());
        if gtk_clipboard_wait_is_target_available(board, private) != 0
            || replaced.get()
            || !allowed(view)
        {
            return ptr::null_mut();
        }
        gtk_clipboard_wait_for_text(board)
    });
    g_signal_handler_disconnect(board, signal);
    if raw.is_null() {
        return 1;
    }
    let value = text(raw);
    g_free(raw.cast());
    if dirty
        || replaced.get()
        || value.is_empty()
        || value.len() > 1_048_576
        || target.check().is_err()
    {
        return 1;
    }
    if action == "paste-plain" {
        let _ = target.write(|buf| {
            let (mut a, mut z) = (Iter::default(), Iter::default());
            let selected = gtk_text_buffer_get_selection_bounds(buf, &mut a, &mut z) != 0;
            if !editable(&a, &z) || selected && selected_text(buf, &a, &z).is_none() {
                return false;
            }
            if selected {
                let start = gtk_text_iter_get_offset(&a);
                let remaining =
                    gtk_text_buffer_get_char_count(buf) - (gtk_text_iter_get_offset(&z) - start);
                if gtk_text_buffer_delete_selection(buf, 1, 1) == 0
                    || gtk_text_buffer_get_char_count(buf) != remaining
                    || !target.same_destination((start, start, start))
                {
                    return false;
                }
            }
            gtk_text_buffer_insert_at_cursor(buf, value.as_ptr().cast(), value.len() as i32);
            true
        });
    } else {
        let out = if action == "copy-convert" {
            actions::preview(cfg, &value, source(&value), true).0
        } else {
            transform::translit(cfg, &value, source(&value))
        };
        if out != value && !out.is_empty() && out.len() <= 1_048_576 && !out.contains('\0') {
            gtk_clipboard_set_text(board, out.as_ptr().cast(), out.len() as i32);
            if cfg.enabled("clipboard-preview") && target.check().is_ok() {
                clipboard_ui::preview(&target, &out);
            }
        }
    }
    1
}
