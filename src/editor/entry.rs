//! Opt-in support for editable, visible single-line GTK 3 fields.
use super::*;

#[link(name = "libgtk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gtk_entry_get_type() -> usize;
    fn g_type_name_from_instance(w: P) -> *const c_char;
    fn g_object_ref(o: P) -> P;
    fn gtk_entry_buffer_get_length(buffer: P) -> u32;
    fn gtk_entry_buffer_get_text(buffer: P) -> *const c_char;
    fn gtk_entry_buffer_delete_text(buffer: P, start: u32, count: i32) -> u32;
    fn g_utf8_offset_to_pointer(text: *const c_char, index: libc::c_long) -> *const c_char;
    fn gtk_entry_get_input_purpose(w: P) -> i32;
    fn gtk_entry_get_input_hints(w: P) -> u32;
    fn gtk_entry_get_visibility(w: P) -> i32;
    fn gtk_editable_get_editable(w: P) -> i32;
}

pub(super) unsafe fn is_entry(w: P) -> bool {
    !w.is_null()
        && g_type_check_instance_is_a(w, gtk_entry_get_type()) != 0
        && std::ffi::CStr::from_ptr(g_type_name_from_instance(w)) == c"GtkEntry"
}

pub(super) unsafe fn allowed(w: P) -> bool {
    gtk_widget_has_focus(w) != 0
        && gtk_entry_get_visibility(w) != 0
        && gtk_editable_get_editable(w) != 0
        && gtk_entry_get_input_purpose(w) == 0
        && gtk_entry_get_input_hints(w) & (2 | 1 << 11) == 0
        && preferences().is_some_and(|cfg| cfg.enabled("single-line"))
}

#[link(name = "libgtk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gtk_entry_get_buffer(w: P) -> P;
    fn gtk_entry_get_text_length(w: P) -> u16;
    fn gtk_entry_get_max_length(w: P) -> i32;
    fn gtk_editable_get_position(w: P) -> i32;
    fn gtk_editable_select_region(w: P, start: i32, end: i32);
    fn gtk_editable_get_selection_bounds(w: P, left: *mut i32, right: *mut i32) -> i32;
    fn gtk_editable_get_chars(w: P, start: i32, end: i32) -> *mut c_char;
    fn gtk_editable_delete_text(w: P, start: i32, end: i32);
    fn gtk_editable_insert_text(w: P, string: *const c_char, n: i32, pos: *mut i32);
}

pub(super) unsafe extern "C" fn edited(_: P, data: P) {
    (*data.cast::<Editor>()).undo = None;
}
pub(super) unsafe fn at_start(view: P) -> bool {
    gtk_editable_get_position(view) == 0
}

unsafe fn slice(w: P, left: i32, right: i32) -> String {
    let raw = gtk_editable_get_chars(w, left, right);
    let s = text(raw);
    g_free(raw.cast());
    s
}

#[derive(Clone, Copy, PartialEq)]
struct Marks {
    start: i32,
    end: i32,
    reverse: Option<bool>,
}
unsafe fn marks(w: P) -> Marks {
    let cursor = gtk_editable_get_position(w);
    let (mut a, mut b) = (cursor, cursor);
    if gtk_editable_get_selection_bounds(w, &mut a, &mut b) != 0 {
        Marks {
            start: a.min(b),
            end: a.max(b),
            reverse: Some(cursor == a.min(b)),
        }
    } else {
        Marks {
            start: cursor,
            end: cursor,
            reverse: None,
        }
    }
}

struct Field {
    w: P,
    buffer: P,
    marks: Marks,
    length: i32,
}

impl Field {
    unsafe fn valid(&self) -> bool {
        allowed(self.w) && gtk_entry_get_buffer(self.w) == self.buffer
    }

    // Keep the existing read bound. Only an automatic space may extend the
    // replacement to the preceding initial, with the same checks as IBus.
    unsafe fn preview(
        &self,
        cfg: &Config,
        lang: &str,
        auto: bool,
    ) -> Option<(String, String, String)> {
        let m = self.marks;
        let old = if m.reverse.is_some() {
            (m.end - m.start <= 1024).then(|| slice(self.w, m.start, m.end))?
        } else {
            if m.end < self.length
                && !slice(self.w, m.end, m.end + 1).starts_with(char::is_whitespace)
            {
                return None;
            }
            let prefix = slice(self.w, (m.end - 129).max(0), m.end);
            let token = prefix.rsplit(char::is_whitespace).next()?;
            if token.is_empty() || token.chars().count() > 128 {
                return None;
            }
            if auto
                && lang == "EN"
                && let Some(left) = prefix.strip_suffix(token)?.strip_suffix(' ')
                && let Some(head) = left.rsplit(char::is_whitespace).next()
                && let Some(pair) = actions::leading_pair(
                    cfg,
                    head,
                    token,
                    &actions::recent_scripts(left.strip_suffix(head)?),
                )
            {
                return Some((format!("{head} {token}"), pair, "RU".into()));
            }
            token.to_owned()
        };
        let (new, next) = actions::preview(cfg, &old, lang, !auto);
        Some((old, new, next))
    }

    unsafe fn replace(
        &self,
        old: &str,
        new: &str,
        cfg: &Config,
        epoch: &str,
        boundary: bool,
    ) -> Option<i32> {
        let w = self.w;
        let start = self.marks.end - old.chars().count() as i32;
        let added = new.chars().count() as i32;
        let max = gtk_entry_get_max_length(w);
        // Reserve room for an insert-first operation in each direction.
        if start < 0
            || new.is_empty()
            || added > 1025
            || new.chars().any(char::is_control)
            || self.length + added + i32::from(boundary) > if max == 0 { 65535 } else { max }
            || !self.valid()
            || marks(w) != self.marks
            || slice(w, start, self.marks.end) != old
            || preferences().as_deref() != Some(cfg)
            || online().as_deref() != Some(epoch)
        {
            return None;
        }
        // Keep the original buffer alive through synchronous changed handlers.
        struct Hold(P);
        impl Drop for Hold {
            fn drop(&mut self) {
                unsafe { g_object_unref(self.0) }
            }
        }
        let held = Hold(g_object_ref(self.buffer));
        let mut pos = start;
        gtk_editable_insert_text(w, new.as_ptr().cast(), new.len() as i32, &mut pos);
        let end = start + added;
        let ready = || {
            self.valid()
                && i32::from(gtk_entry_get_text_length(w)) == self.length + added
                && slice(w, start, end) == new
                && slice(w, end, self.marks.end + added) == old
        };
        // An application may swap buffers, or veto deletion of the original.
        // Roll back only our own exact insertion, never touch a new buffer.
        let rollback = || {
            if pos != end || gtk_entry_buffer_get_length(held.0) as i32 != self.length + added {
                return;
            }
            let base = gtk_entry_buffer_get_text(held.0);
            let begin = g_utf8_offset_to_pointer(base, start.into());
            let finish = g_utf8_offset_to_pointer(base, end.into());
            let bytes =
                std::slice::from_raw_parts(begin.cast::<u8>(), finish.offset_from(begin) as usize);
            if bytes == new.as_bytes() {
                gtk_entry_buffer_delete_text(held.0, start as u32, added);
            }
        };
        if !ready() {
            rollback();
            return None;
        }
        gtk_editable_delete_text(w, end, self.marks.end + added);
        if ready() {
            rollback();
            return None;
        }
        if !self.valid()
            || i32::from(gtk_entry_get_text_length(w)) != self.length + end - self.marks.end
            || slice(w, start, end) != new
        {
            return None;
        }
        match self.marks.reverse {
            Some(true) => gtk_editable_select_region(w, end, start),
            Some(false) => gtk_editable_select_region(w, start, end),
            None => gtk_editable_set_position(w, end),
        }
        self.valid().then_some(end)
    }
}

pub(super) unsafe fn key(w: P, event: P, data: P) -> i32 {
    if !allowed(w) {
        return 0;
    }
    let ed = data.cast::<Editor>();
    let (mut symbol, mut state) = (0, 0);
    if gdk_event_get_keyval(event, &mut symbol) == 0 || gdk_event_get_state(event, &mut state) == 0
    {
        return 0;
    }
    let mods = state & (1 | 4 | 8 | 1 << 26 | 1 << 27 | 1 << 28);
    let Some(cfg) = preferences() else { return 0 };
    let exclusion = excluded(w, &cfg, "exceptions");
    if exclusion == Some("all") {
        (*ed).undo = None;
        return 0;
    }
    let action = match shortcut(&cfg, symbol, mods, event) {
        command @ ("convert-word" | "convert-selection") => {
            if marks(w).reverse.is_some() != (command == "convert-selection") {
                return 1;
            }
            "convert"
        }
        command => command,
    };
    let auto = action.is_empty() && symbol == 32 && mods == 0 && exclusion.is_none();
    if !auto && !matches!(action, "convert" | "undo" | "switch") {
        if mods == 0 {
            (*ed).undo = None;
        }
        return 0;
    }
    let Some(epoch) = online() else {
        (*ed).undo = None;
        return 0;
    };
    if (*ed).epoch != epoch {
        (*ed).undo = None;
        (*ed).epoch = epoch.clone();
    }
    let current = language();
    if action == "switch" {
        let switched = current.is_some_and(|l| switch(if l == "EN" { "RU" } else { "EN" }));
        if switched {
            (*ed).reset_word(true);
        }
        return switched.into();
    }
    let field = Field {
        w,
        buffer: gtk_entry_get_buffer(w),
        marks: marks(w),
        length: i32::from(gtk_entry_get_text_length(w)),
    };
    if action == "undo" {
        let Some(last) = (*ed).undo.take() else {
            return 0;
        };
        if field.buffer != last.buffer
            || field.marks.end != last.offset
            || field.marks.reverse != last.selection
            || (last.selection.is_some()
                && last.offset - field.marks.start != last.new.chars().count() as i32)
        {
            return 0;
        }
        if field
            .replace(&last.new, &last.old, &cfg, &epoch, false)
            .is_some()
        {
            if let Some(l) = last.lang {
                switch(l);
            }
            ipc::event("undo");
        }
        return 1;
    }
    if auto && (field.marks.reverse.is_some() || current.is_none()) {
        return 0;
    }
    let Some((mut old, mut new, next)) = field.preview(&cfg, current.unwrap_or("EN"), auto) else {
        return 0;
    };
    if old == new {
        return 0;
    }
    if auto {
        old.push(' ');
        new.push(' ');
    }
    let token = if auto { old.trim_end() } else { &old };
    let Some(offset) = field.replace(token, &new, &cfg, &epoch, auto) else {
        // Never forward the original key into a different buffer after a
        // synchronous GTK handler moved focus or changed the contents.
        return (!field.valid()
            || i32::from(gtk_entry_get_text_length(w)) != field.length
            || marks(w) != field.marks)
            .into();
    };
    let changed = current.is_some_and(|lang| lang != next)
        && (field.marks.reverse.is_none() || cfg.enabled("switch-selection"))
        && switch(&next);
    (*ed).undo = Some(Undo {
        buffer: field.buffer,
        old,
        new,
        offset,
        selection: field.marks.reverse,
        tail: 0,
        learn: false,
        early: false,
        template: None,
        lang: if changed { current } else { None },
    });
    ipc::event(if auto { "auto" } else { "convert" });
    1
}
