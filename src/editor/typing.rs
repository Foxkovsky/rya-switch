//! Navigation invalidates pending edits. A key release may complete one
//! high-confidence word, but only after GTK has inserted the actual letter.
use super::context::diary_copy::SelectionWatch;
use super::*;

#[link(name = "libglib-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_source_remove(id: u32) -> i32;
}

pub(super) struct Pending {
    buf: P,
    at: i32,
    symbol: u32,
    epoch: String,
    timer: u32,
    watch: Option<SelectionWatch>,
    revision: std::rc::Weak<Config>,
}

impl Drop for Pending {
    fn drop(&mut self) {
        if self.timer != 0 {
            unsafe {
                g_source_remove(self.timer);
            }
        }
    }
}

pub(super) unsafe fn navigate(view: P, ed: *mut Editor, cfg: &Config, key: u32, mods: u32) -> bool {
    let skip = match key {
        0xff08 => cfg.enabled("ignore-backspace"),
        0xffff | 0xff9f => cfg.enabled("ignore-delete"),
        0xff51..=0xff54 | 0xff96..=0xff99 => cfg.enabled("ignore-arrows"),
        0xff50 | 0xff55..=0xff57 | 0xff95 | 0xff9a..=0xff9c => true,
        0xff09 | 0xff89 | 0xfe20 if cfg.enabled("ignore-tab") => {
            (*ed).reset_word(false);
            return true;
        }
        0xff0d | 0xff8d if cfg.enabled("ignore-enter") => {
            (*ed).reset_word(false);
            return true;
        }
        32 | 0xff09 | 0xff89 | 0xff0d | 0xff8d => {
            return std::mem::take(&mut (*ed).skip_word);
        }
        _ => {
            // Moving onto an empty line or to the beginning of a new word
            // must not suppress correction of freshly typed text.
            if (*ed).skip_word && mods & !1 == 0 && key < 0xff00 {
                if entry::is_entry(view) {
                    if entry::at_start(view) {
                        (*ed).skip_word = false;
                    }
                } else if gtk_text_view_get_editable(view) != 0 && online().is_some() {
                    let buf = gtk_text_view_get_buffer(view);
                    let mut at = Iter::default();
                    gtk_text_buffer_get_iter_at_mark(buf, &mut at, gtk_text_buffer_get_insert(buf));
                    if gtk_text_iter_backward_char(&mut at) == 0
                        || char::from_u32(gtk_text_iter_get_char(&at))
                            .is_some_and(char::is_whitespace)
                    {
                        (*ed).skip_word = false;
                    }
                }
            }
            return false;
        }
    };
    (*ed).reset_word(skip || (*ed).skip_word);
    true
}

pub(super) unsafe fn arm(view: P, symbol: u32, cfg: &Rc<Config>) -> Option<Pending> {
    let ch = char::from_u32(gdk_keyval_to_unicode(symbol))?;
    if !cfg.enabled("auto") || !matches!(ch, 'a'..='z' | 'а'..='я') {
        return None;
    }
    let buf = gtk_text_view_get_buffer(view);
    let (at, start, end) = bounds(buf);
    if at < 5 || start != end {
        return None;
    }
    Some(Pending {
        buf,
        at,
        symbol,
        epoch: online()?,
        timer: 0,
        watch: None,
        revision: Rc::downgrade(cfg),
    })
}

pub(super) unsafe extern "C" fn release(view: P, event: P, data: P) -> i32 {
    let ed = data.cast::<Editor>();
    let mut symbol = 0;
    if let Some(pending) = (*ed).pending.as_mut()
        && pending.timer == 0
        && gdk_event_get_keyval(event, &mut symbol) != 0
        && symbol == pending.symbol
        && gtk_text_view_get_buffer(view) == pending.buf
        && cursor(pending.buf) == pending.at + 1
    {
        // A delimiter, a further letter (including an address suffix), a
        // focus change or widget destruction drops Pending before this timer.
        pending.watch = Some(SelectionWatch::new(pending.buf));
        pending.timer = g_timeout_add(200, finish, view);
    }
    layout::release(view, event, data)
}

unsafe extern "C" fn finish(view: P) -> i32 {
    // The timer is cancelled by the view's state destructor. Retain the
    // widget while nested GTK edit signals can destroy its parent.
    g_object_ref(view);
    let ed = g_object_get_data(view, c"layout-switcher-state".as_ptr()).cast::<Editor>();
    if !ed.is_null()
        && let Some(mut pending) = (*ed).pending.take()
    {
        pending.timer = 0;
        if pending
            .watch
            .as_ref()
            .is_some_and(SelectionWatch::unchanged)
        {
            complete(view, ed, pending);
        }
    }
    g_object_unref(view);
    0
}

unsafe fn complete(view: P, ed: *mut Editor, pending: Pending) {
    let symbol = pending.symbol;
    let buf = pending.buf;
    let end = pending.at + 1;
    if !allowed(view)
        || gtk_text_view_get_editable(view) == 0
        || gtk_text_view_get_buffer(view) != buf
        || bounds(buf) != (end, end, end)
        || online().as_deref() != Some(&pending.epoch)
    {
        return;
    }
    let Some(cfg) = preferences() else { return };
    if !pending.revision.ptr_eq(&Rc::downgrade(&cfg))
        || !cfg.enabled("auto")
        || excluded(view, &cfg, "exceptions").is_some()
    {
        return;
    }
    let mut z = Iter::default();
    gtk_text_buffer_get_iter_at_offset(buf, &mut z, end);
    // Never edit a suffix inside an existing token.
    if gtk_text_iter_get_char(&z) != 0 {
        return;
    }
    let mut a = z;
    for n in 0..=48 {
        let mut prev = a;
        if gtk_text_iter_backward_char(&mut prev) == 0
            || char::from_u32(gtk_text_iter_get_char(&prev)).is_some_and(char::is_whitespace)
        {
            break;
        }
        if n == 48 {
            return;
        }
        a = prev;
    }
    let start = gtk_text_iter_get_offset(&a);
    if end - start < 6 || !editable(&a, &z) {
        return;
    }
    let Some(old) = selected_text(buf, &a, &z) else {
        return;
    };
    if old.chars().last().map(u32::from) != Some(gdk_keyval_to_unicode(symbol)) {
        return;
    }
    let Some(lang) = language() else { return };
    let Some((new, next)) = actions::early(&cfg, &old, lang) else {
        return;
    };
    if (*ed).epoch != pending.epoch {
        *ed = Editor {
            epoch: pending.epoch.clone(),
            ..Editor::default()
        };
    }
    let target = Target::new(view, ed, &pending.epoch, &cfg);
    if target.replace(start, &old, &new, None, 0).is_err() {
        return;
    }
    if !switch(&next) {
        // A failed hand-off would leave the next key in the wrong language.
        let restored = Target::new(view, ed, &pending.epoch, &cfg);
        let _ = restored.replace(start, &new, &old, None, 0);
        return;
    }
    (*ed).undo = Some(Undo {
        buffer: buf,
        offset: start + new.chars().count() as i32,
        old,
        new,
        selection: None,
        tail: 0,
        learn: cfg.enabled("learning"),
        lang: Some(lang),
        early: true,
        template: None,
    });
    ipc::event("auto");
}
