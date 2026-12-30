//! Proof of one local GtkTextView copy. Nothing subscribes to global clipboard
//! changes. The proof holds neither text nor a reference to the clipboard data.
use super::*;
use crate::records;
use std::cell::Cell;
use std::hash::{BuildHasher, RandomState};
use std::rc::Weak;

#[link(name = "libgdk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gdk_selection_owner_get_for_display(display: P, selection: P) -> P;
    fn gdk_window_get_user_data(window: P, data: *mut P);
    fn gdk_window_get_window_type(window: P) -> i32;
}
#[link(name = "libgtk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gtk_clipboard_wait_for_contents(board: P, target: P) -> P;
    fn gtk_selection_data_get_data_with_length(data: P, length: *mut i32) -> *const u8;
    fn gtk_selection_data_free(data: P);
    fn gtk_text_buffer_get_selection_bound(buf: P) -> P;
}
#[link(name = "libgobject-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_signal_handler_is_connected(object: P, handler: u64) -> i32;
}

// Equal offsets do not prove that the same selection survived a nested GTK
// signal. Watch mutations without reading a single character in manual mode.
pub(in crate::editor) struct SelectionWatch {
    dirty: Box<Cell<bool>>,
    handlers: Vec<(P, u64)>,
}

impl SelectionWatch {
    pub(in crate::editor) unsafe fn new(buf: P) -> Self {
        unsafe extern "C" fn changed(_: P, flag: P) {
            (*flag.cast::<Cell<bool>>()).set(true);
        }
        unsafe extern "C" fn moved(buf: P, _: P, mark: P, flag: P) {
            if mark == gtk_text_buffer_get_insert(buf)
                || mark == gtk_text_buffer_get_selection_bound(buf)
            {
                changed(buf, flag);
            }
        }
        unsafe extern "C" fn tagged(buf: P, _: P, _: P, _: P, flag: P) {
            changed(buf, flag);
        }
        let mut watch = Self {
            dirty: Box::default(),
            handlers: Vec::new(),
        };
        watch.connect(buf, c"changed", changed as *const ());
        watch.connect(buf, c"mark-set", moved as *const ());
        watch.connect(buf, c"apply-tag", tagged as *const ());
        watch.connect(buf, c"remove-tag", tagged as *const ());
        watch
    }

    // Only the modal confirmation holds the view. A pending copy belongs
    // to the view itself and must never retain it through a reference cycle.
    pub(super) unsafe fn during_dialog(&mut self, view: P) {
        unsafe extern "C" fn notify(_: P, _: P, flag: P) {
            (*flag.cast::<Cell<bool>>()).set(true);
        }
        for signal in [
            c"notify::buffer",
            c"notify::input-purpose",
            c"notify::input-hints",
            c"notify::editable",
        ] {
            self.connect(view, signal, notify as *const ());
        }
    }

    unsafe fn connect(&mut self, object: P, signal: &std::ffi::CStr, callback: *const ()) {
        let flag = ptr::from_ref(self.dirty.as_ref()).cast_mut().cast();
        let id = g_signal_connect_data(object, signal.as_ptr(), callback, flag, ptr::null(), 0);
        self.handlers.push((g_object_ref(object), id));
    }

    pub(in crate::editor) fn unchanged(&self) -> bool {
        !self.dirty.get()
    }
}

impl Drop for SelectionWatch {
    fn drop(&mut self) {
        // The flag outlives every handler, even if the buffer is detached or
        // the dialog's parent is destroyed inside gtk_dialog_run.
        unsafe {
            for &(object, id) in &self.handlers {
                if g_signal_handler_is_connected(object, id) != 0 {
                    g_signal_handler_disconnect(object, id);
                }
                g_object_unref(object);
            }
        }
    }
}

// GTK 3 copies rich text using set_with_data, so gtk_clipboard_get_owner
// is null. Require the local GDK selection window and GTK's same-app target.
// The target is an opaque identifier, never cast to or used as a pointer.
type Mark = (P, [u8; size_of::<usize>()]);

unsafe fn local() -> Option<(P, P)> {
    let display = gdk_display_get_default();
    let atom = gdk_atom_intern_static_string(c"CLIPBOARD".as_ptr());
    let owner = gdk_selection_owner_get_for_display(display, atom);
    const GDK_WINDOW_FOREIGN: i32 = 4;
    if owner.is_null() || gdk_window_get_window_type(owner) == GDK_WINDOW_FOREIGN {
        return None;
    }
    let mut widget = ptr::null_mut();
    gdk_window_get_user_data(owner, &mut widget);
    if widget.is_null() {
        return None;
    }
    let board = gtk_clipboard_get_for_display(display, atom);
    (!board.is_null()).then_some((board, owner))
}

unsafe fn inspect<T>(board: P, target: *const c_char, read: impl FnOnce(&[u8]) -> T) -> Option<T> {
    let item = gtk_clipboard_wait_for_contents(board, gdk_atom_intern_static_string(target));
    if item.is_null() {
        return None;
    }
    let mut size = 0;
    let raw = gtk_selection_data_get_data_with_length(item, &mut size);
    let value = (!raw.is_null() && (1..=4096).contains(&size))
        .then(|| read(std::slice::from_raw_parts(raw, size as usize)));
    gtk_selection_data_free(item);
    value
}

unsafe fn marker() -> Option<Mark> {
    let (board, owner) = local()?;
    let id = inspect(board, c"GTK_TEXT_BUFFER_CONTENTS".as_ptr(), |data| {
        data.try_into().ok()
    })??;
    (local() == Some((board, owner))).then_some((owner, id))
}

pub(in crate::editor) struct Origin {
    cfg: Weak<Config>,
    epoch: String,
    win: P,
    buf: P,
    marks: (i32, i32, i32),
    watch: SelectionWatch,
    stamp: Option<Mark>,
    automatic: Option<(RandomState, u64)>,
}

impl Origin {
    fn current(&self, target: &Target) -> bool {
        self.watch.unchanged()
            && self.epoch == target.epoch
            && target.win == Some(self.win)
            && self.buf == target.buf
            && self.marks == target.marks
            && target.exclusion.is_none()
            && preferences().is_some_and(|cfg| self.cfg.ptr_eq(&Rc::downgrade(&cfg)))
    }

    unsafe fn matches(&self, value: &str) -> bool {
        let Some((board, owner)) = local() else {
            return false;
        };
        let private = gdk_atom_intern_static_string(c"x-kde-passwordManagerHint".as_ptr());
        self.stamp.is_some_and(|s| s.0 == owner)
            && marker() == self.stamp
            && gtk_clipboard_wait_is_target_available(board, private) == 0
            && local() == Some((board, owner))
            && inspect(board, c"UTF8_STRING".as_ptr(), |data| {
                data == value.as_bytes()
            }) == Some(true)
            && marker() == self.stamp
    }
}

unsafe extern "C" fn before(view: P, data: P) {
    let ed = data.cast::<Editor>();
    (*ed).copying = None;
    (*ed).copied = None;
    let Some(cfg) = preferences() else { return };
    if !cfg.enabled("diary")
        || !(cfg.enabled("diary-on-copy")
            || cfg
                .lists
                .get("hotkeys")
                .is_some_and(|h| h.contains_key("diary-clipboard")))
        || !allowed(view)
        || gtk_text_view_get_editable(view) == 0
        || excluded(view, &cfg, "exceptions").is_some()
    {
        return;
    }
    let (Some(win), Some(epoch)) = (window(view), online()) else {
        return;
    };
    let buf = gtk_text_view_get_buffer(view);
    let marks = bounds(buf);
    let (mut a, mut z) = (Iter::default(), Iter::default());
    if !(1..=1024).contains(&(marks.2 - marks.1))
        || gtk_text_buffer_get_selection_bounds(buf, &mut a, &mut z) == 0
        || !editable(&a, &z)
    {
        return;
    }
    if (*ed).epoch != epoch {
        *ed = Editor {
            epoch: epoch.clone(),
            ..Editor::default()
        };
    }
    // Other handlers may replace the selection without changing its offsets.
    // Only the opt-in automatic path inspects text during the copy action.
    let automatic = if cfg.enabled("diary-on-copy") {
        let Some(value) = selected_text(buf, &a, &z) else {
            return;
        };
        if !clipboard_ui::meets_threshold(&cfg, &value) {
            return;
        }
        let key = RandomState::new();
        let fingerprint = key.hash_one(&value);
        Some((key, fingerprint))
    } else {
        None
    };
    let watch = SelectionWatch::new(buf);
    let stamp = marker();
    (*ed).copying = Some(Origin {
        cfg: Rc::downgrade(&cfg),
        epoch,
        win,
        buf,
        marks,
        watch,
        stamp,
        automatic,
    });
}

unsafe extern "C" fn after(view: P, data: P) {
    let ed = data.cast::<Editor>();
    let Some(mut origin) = (*ed).copying.take() else {
        return;
    };
    let Some(cfg) = origin.cfg.upgrade() else {
        return;
    };
    let epoch = origin.epoch.clone();
    let target = Target::new(view, ed, &epoch, &cfg);
    if !origin.current(&target) || target.check().is_err() {
        return;
    }
    let Some(stamp) = marker() else { return };
    if origin.stamp == Some(stamp) || target.check().is_err() {
        return;
    }
    origin.stamp = Some(stamp);
    if origin.automatic.is_some() {
        save(&target, origin);
    } else {
        (*ed).copied = Some(origin);
    }
}

pub(in crate::editor) unsafe fn install(view: P, data: P) {
    // Let GTK's own default handler copy the original rich selection.
    for (cb, flags) in [(before as *const (), 0), (after as *const (), 1)] {
        g_signal_connect_data(
            view,
            c"copy-clipboard".as_ptr(),
            cb,
            data,
            ptr::null(),
            flags,
        );
    }
}

pub(super) unsafe fn manual(target: &Target) {
    let Some(origin) = (*target.ed).copied.take() else {
        tip(
            target.view,
            "Включите дневник и скопируйте выделенную строку в этом поле.",
        );
        return;
    };
    save(target, origin);
}

unsafe fn save(target: &Target, origin: Origin) {
    if !origin.current(target) || target.check().is_err() {
        return;
    }
    let Some(value) = clipboard_ui::selection(target) else {
        return;
    };
    let automatic = origin.automatic.is_some();
    if let Some((key, previous)) = &origin.automatic
        && key.hash_one(&value) != *previous
    {
        return;
    }
    if !clipboard_ui::meets_threshold(target.cfg, &value)
        || !origin.matches(&value)
        || !origin.current(target)
        || target.check().is_err()
        || clipboard_ui::selection(target).as_deref() != Some(&value)
    {
        if !automatic && target.check().is_ok() {
            tip(
                target.view,
                "Проверьте длину строки и повторите копирование в этом поле.",
            );
        }
        return;
    }
    let dialog = if automatic {
        None
    } else {
        let Some(dialog) = clipboard_ui::confirm_diary(
            target,
            "Добавить копию в дневник?",
            &value,
            || origin.current(target) && origin.matches(&value) && origin.current(target),
        ) else {
            return;
        };
        Some(dialog)
    };
    let result = records::add_diary_copy(
        &value,
        clipboard_ui::group(origin.win),
        automatic,
        target.cfg,
        &|| clipboard_ui::same_revision(target),
    );
    drop(dialog);
    if gtk_widget_get_toplevel(target.view) == origin.win {
        if let Err(message) = result {
            tip(target.view, &message);
        } else if !automatic {
            tip(target.view, "Копия добавлена в дневник.");
        }
    }
}
