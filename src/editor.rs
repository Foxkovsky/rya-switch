#![allow(unsafe_op_in_unsafe_fn)]
use crate::gtk::*;
mod context;
mod entry;
mod layout;
mod typing;
use context::*;
use std::cell::RefCell;
use std::os::unix::fs::MetadataExt;
use std::rc::Rc;
#[link(name = "libX11.so.6", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn XkbGetState(display: P, device: u32, state: *mut [u32; 16]) -> i32;
    fn XkbLockGroup(display: P, device: u32, group: u32) -> i32;
    fn XFlush(display: P) -> i32;
    fn XInternAtom(d: P, n: *const c_char, only: i32) -> libc::c_ulong;
    fn XDefaultRootWindow(d: P) -> libc::c_ulong;
    fn XFree(p: P) -> i32;
    fn XGetWindowProperty(
        d: P,
        w: libc::c_ulong,
        prop: libc::c_ulong,
        start: libc::c_long,
        len: libc::c_long,
        del: i32,
        ty: libc::c_ulong,
        actual: *mut libc::c_ulong,
        format: *mut i32,
        n: *mut libc::c_ulong,
        after: *mut libc::c_ulong,
        out: *mut *mut u8,
    ) -> i32;
}

fn xdisplay() -> Option<P> {
    unsafe {
        let d = gdk_display_get_default();
        if d.is_null() || g_type_check_instance_is_a(d, gdk_x11_display_get_type()) == 0 {
            return None;
        }
        Some(gdk_x11_display_get_xdisplay(d))
    }
}
// XKB names, not the presence of a Latin letter, distinguish US/GB from
// other layouts such as DE. Leave unknown groups untouched.
fn groups(d: P) -> Vec<Option<&'static str>> {
    unsafe {
        let atom = XInternAtom(d, c"_XKB_RULES_NAMES".as_ptr(), 1);
        if atom == 0 {
            return vec![];
        }
        let (mut ty, mut format, mut n, mut left, mut raw) = (0, 0, 0, 0, ptr::null_mut());
        if XGetWindowProperty(
            d,
            XDefaultRootWindow(d),
            atom,
            0,
            1024,
            0,
            31,
            &mut ty,
            &mut format,
            &mut n,
            &mut left,
            &mut raw,
        ) != 0
            || raw.is_null()
        {
            return vec![];
        }
        let mut result = Vec::new();
        if format == 8 && ty == 31 && left == 0 {
            let bytes = std::slice::from_raw_parts(raw, n as usize);
            if let Some(names) = bytes.split(|&v| v == 0).nth(2) {
                result = names
                    .split(|&v| v == b',')
                    .map(|v| match v {
                        b"us" | b"gb" => Some("EN"),
                        b"ru" => Some("RU"),
                        _ => None,
                    })
                    .collect();
            }
        }
        XFree(raw.cast());
        result
    }
}
pub fn language() -> Option<&'static str> {
    let Some(d) = xdisplay() else {
        crate::cinnamon::init();
        return crate::cinnamon::language();
    };
    let mut state = [0u32; 16];
    // XkbStateRec starts with an unsigned byte holding the effective group.
    if unsafe { XkbGetState(d, 0x100, &mut state) } != 0 {
        return None;
    }
    groups(d)
        .get(state[0].to_ne_bytes()[0] as usize)
        .copied()
        .flatten()
}
pub(crate) fn diagnostic_x11() -> Option<(&'static str, bool)> {
    let names = groups(xdisplay()?);
    Some((
        language()?,
        names.contains(&Some("RU")) && names.contains(&Some("EN")),
    ))
}
pub fn switch(lang: &str) -> bool {
    let Some(d) = xdisplay() else {
        return crate::cinnamon::switch(lang);
    };
    let Some(group) = groups(d)
        .iter()
        .position(|v| *v == Some(lang))
        .map(|n| n as u32)
    else {
        return false;
    };
    unsafe {
        let success = XkbLockGroup(d, 0x100, group) != 0;
        XFlush(d);
        success
    }
}

// An opt-in GTK module, loaded only into the exact process launched with "run".
// It handles ordinary GtkTextView documents and opted-in visible GtkEntry fields locally. No global keyboard hooks,
// synthetic keystrokes, clipboard monitoring, or processing of password fields.
use crate::{
    actions,
    config::{self, Config},
    ipc,
};
use std::ffi::c_char;
use std::ptr;

// GtkTextIter is an opaque, stack-allocated struct. This aligned storage covers
// the GTK3 ABI on both 32- and 64-bit Linux. Never reuse an iter after mutation.
#[derive(Clone, Copy, Default)]
#[repr(C, align(8))]
struct Iter([u64; 16]);
#[link(name = "libgtk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gtk_widget_get_type() -> usize;
    fn gtk_text_view_get_type() -> usize;
    fn gtk_text_view_get_editable(view: P) -> i32;
    fn gtk_text_view_get_input_purpose(view: P) -> i32;
    fn gtk_text_view_get_input_hints(view: P) -> u32;
    fn gtk_text_view_get_buffer(view: P) -> P;
    fn gtk_text_buffer_get_selection_bounds(buf: P, a: *mut Iter, b: *mut Iter) -> i32;
    fn gtk_text_buffer_get_text(buf: P, a: *const Iter, b: *const Iter, hidden: i32)
    -> *mut c_char;
    fn gtk_text_buffer_begin_user_action(buf: P);
    fn gtk_text_buffer_end_user_action(buf: P);
    fn gtk_text_buffer_delete(buf: P, a: *mut Iter, b: *mut Iter);
    fn gtk_text_buffer_insert(buf: P, a: *mut Iter, text: *const c_char, n: i32);
    fn gtk_text_iter_backward_char(i: *mut Iter) -> i32;
    fn gtk_text_iter_get_char(i: *const Iter) -> u32;
    fn gtk_text_iter_get_offset(i: *const Iter) -> i32;
    fn gtk_text_iter_forward_char(i: *mut Iter) -> i32;
    fn gtk_text_iter_can_insert(i: *const Iter, default_editable: i32) -> i32;
    fn gtk_text_iter_editable(i: *const Iter, default_editable: i32) -> i32;
}
#[link(name = "libgobject-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_type_class_ref(ty: usize) -> P;
    fn g_type_class_unref(class: P);
    fn g_signal_lookup(name: *const c_char, ty: usize) -> u32;
    fn g_signal_add_emission_hook(
        id: u32,
        detail: u32,
        hook: unsafe extern "C" fn(P, u32, P, P) -> i32,
        data: P,
        free: P,
    ) -> usize;
    fn g_value_get_object(v: P) -> P;
    fn g_object_get_data(w: P, name: *const c_char) -> P;
    fn g_object_set_data_full(w: P, name: *const c_char, data: P, free: unsafe extern "C" fn(P));
}
#[link(name = "libgdk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gdk_event_get_keycode(event: P, code: *mut u16) -> i32;
    fn gdk_event_get_keyval(event: P, key: *mut u32) -> i32;
    fn gdk_event_get_state(event: P, mask: *mut u32) -> i32;
    fn gdk_event_get_event_type(event: P) -> i32;
    fn gdk_event_get_button(event: P, button: *mut u32) -> i32;
    fn gdk_keyval_to_lower(key: u32) -> u32;
    fn gdk_keyval_to_unicode(key: u32) -> u32;
}

#[derive(Default)]
struct Editor {
    skip_word: bool,
    pending: Option<typing::Pending>,
    copying: Option<diary_copy::Origin>,
    copied: Option<diary_copy::Origin>,
    undo: Option<Undo>,
    double: bool,
    epoch: String,
    lesson: Option<(String, u32)>,
}
impl Editor {
    fn reset_word(&mut self, skip: bool) {
        self.skip_word = skip;
        self.pending = None;
        self.undo = None;
        self.lesson = None;
        self.copying = None;
        self.copied = None;
    }
}
struct Undo {
    buffer: P,
    old: String,
    new: String,
    offset: i32,
    selection: Option<bool>,
    tail: i32,
    learn: bool,
    lang: Option<&'static str>,
    // A template can leave the caret inside its text while replacing a selection.
    template: Option<(i32, Option<bool>)>,
    early: bool,
}
unsafe extern "C" fn drop_state(raw: P) {
    drop(Box::from_raw(raw.cast::<Editor>()))
}
unsafe extern "C" fn attach(_hint: P, _n: u32, values: P, _data: P) -> i32 {
    let w = g_value_get_object(values);
    let name = c"layout-switcher-state".as_ptr();
    if w.is_null()
        || (g_type_check_instance_is_a(w, gtk_text_view_get_type()) == 0 && !entry::is_entry(w))
    {
        return 1;
    }
    if g_object_get_data(w, name).is_null() {
        if xdisplay().is_none() {
            crate::cinnamon::init();
        }
        let state = Box::into_raw(Box::<Editor>::default()).cast();
        g_object_set_data_full(w, name, state, drop_state);
        if entry::is_entry(w) {
            g_signal_connect_data(
                w,
                c"changed".as_ptr(),
                entry::edited as *const (),
                state,
                ptr::null(),
                0,
            );
            g_signal_connect_data(
                w,
                c"notify::visibility".as_ptr(),
                clear as *const (),
                state,
                ptr::null(),
                0,
            );
        } else {
            diary_copy::install(w, state);
        }
        for (signal, handler) in [
            (c"key-press-event", key as *const ()),
            (c"key-release-event", typing::release as *const ()),
            (c"notify::buffer", clear as *const ()),
            (c"notify::input-purpose", clear as *const ()),
            (c"notify::input-hints", clear as *const ()),
            (c"notify::editable", clear as *const ()),
            (c"focus-out-event", blur as *const ()),
            (c"button-press-event", mouse as *const ()),
            (c"button-release-event", mouse as *const ()),
        ] {
            g_signal_connect_data(w, signal.as_ptr(), handler, state, ptr::null(), 0);
        }
    }
    layout::focus(w);
    1
}
/// GTK module entry point. Register views at focus time and let GTK free their state.
#[unsafe(no_mangle)]
unsafe extern "C" fn gtk_module_init(_argc: P, _argv: P) {
    if std::env::var("LAYOUT_SWITCHER_PID").ok() != Some(std::process::id().to_string()) {
        return;
    }
    // Do the one-time dictionary setup before accepting keystrokes.
    actions::warm_up();
    // GTK may load modules before GtkWidget's class has registered its signals.
    let class = g_type_class_ref(gtk_widget_get_type());
    if class.is_null() {
        return;
    }
    let id = g_signal_lookup(c"focus-in-event".as_ptr(), gtk_widget_get_type());
    if id != 0 {
        g_signal_add_emission_hook(id, 0, attach, ptr::null_mut(), ptr::null_mut());
    }
    g_type_class_unref(class);
}
unsafe extern "C" fn clear(w: P, _spec: P, data: P) {
    layout::changed(w);
    *data.cast::<Editor>() = Editor::default();
}
unsafe extern "C" fn blur(view: P, _event: P, data: P) -> i32 {
    layout::blur(view);
    *data.cast::<Editor>() = Editor::default();
    0
}
unsafe fn allowed(view: P) -> bool {
    if entry::is_entry(view) {
        return entry::allowed(view);
    }
    gtk_widget_has_focus(view) != 0
        && gtk_text_view_get_input_purpose(view) == 0
        && gtk_text_view_get_input_hints(view) & (1 << 11) == 0
}
struct Snapshot {
    inode: u64,
    mtime: i64,
    nanos: i64,
    config: Rc<Config>,
}
thread_local! {static SETTINGS:RefCell<Option<Snapshot>>=const{RefCell::new(None)};}
fn preferences() -> Option<Rc<Config>> {
    // Atomic saves replace the inode. Avoid parsing profiles on each key.
    let path = config::storage_dir().ok()?.join("config.json");
    SETTINGS.with_borrow_mut(|cache| {
        let meta = match std::fs::symlink_metadata(path) {
            Ok(m) if m.is_file() => m,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                *cache = None;
                return Some(Rc::new(Config::default()));
            }
            _ => return None,
        };
        if let Some(prev) = cache.as_ref()
            && prev.inode == meta.ino()
            && prev.mtime == meta.mtime()
            && prev.nanos == meta.mtime_nsec()
        {
            return Some(prev.config.clone());
        }
        let current = Rc::new(Config::load().ok()?);
        *cache = Some(Snapshot {
            inode: meta.ino(),
            mtime: meta.mtime(),
            nanos: meta.mtime_nsec(),
            config: current.clone(),
        });
        Some(current)
    })
}
unsafe fn selected_text(b: P, a: &Iter, z: &Iter) -> Option<String> {
    if !(1..=1024).contains(&(gtk_text_iter_get_offset(z) - gtk_text_iter_get_offset(a))) {
        return None;
    }
    let raw = gtk_text_buffer_get_text(b, a, z, 0);
    let value = text(raw);
    g_free(raw.cast());
    (value.chars().count() as i32 == gtk_text_iter_get_offset(z) - gtk_text_iter_get_offset(a))
        .then_some(value)
}
unsafe fn find(view: P, cfg: &Config, prefix: Option<char>, manual: bool) -> bool {
    if !allowed(view)
        || online().is_none()
        || excluded(view, cfg, "search-exceptions").is_some_and(|s| s == "all" || !manual)
        || excluded(view, cfg, "exceptions") == Some("all")
    {
        return false;
    }
    // An active, explicitly bound search chord owns the keystroke. Returning
    // false can insert its letter over the selection (e.g. Super+S in Xed).
    // Automatic search must still propagate input on failure.
    let mut query = String::new();
    if let Some(ch) = prefix {
        query.push(ch)
    } else {
        let buf = gtk_text_view_get_buffer(view);
        let (mut a, mut z) = (Iter::default(), Iter::default());
        if gtk_text_buffer_get_selection_bounds(buf, &mut a, &mut z) != 0 {
            let Some(s) = selected_text(buf, &a, &z) else {
                return manual;
            };
            query = s;
        }
    }
    if !manual && query.trim().is_empty() {
        return false;
    }
    let accepted = !query.chars().any(char::is_control)
        && ipc::send(&format!("find {query}")).is_ok_and(|s| s == "ok");
    manual || accepted
}
unsafe extern "C" fn mouse(view: P, event: P, data: P) -> i32 {
    layout::cancel_tap();
    let state = data.cast::<Editor>();
    let mut button = 0;
    if !allowed(view) || gdk_event_get_button(event, &mut button) == 0 || button != 1 {
        return 0;
    }
    if entry::is_entry(view) || gtk_text_view_get_editable(view) != 0 {
        (*state).reset_word(true);
        return 0;
    }
    match gdk_event_get_event_type(event) {
        5 => (*state).double = true, // GDK_2BUTTON_PRESS
        7 if std::mem::take(&mut (*state).double) => {
            if let Some(cfg) = preferences()
                && cfg.enabled("search-double-click")
            {
                find(view, &cfg, None, false);
            }
        }
        _ => {}
    }
    0
}
unsafe fn editable(a: &Iter, z: &Iter) -> bool {
    if gtk_text_iter_can_insert(a, 1) == 0 {
        return false;
    }
    let mut scan = *a;
    while gtk_text_iter_get_offset(&scan) < gtk_text_iter_get_offset(z) {
        if gtk_text_iter_editable(&scan, 1) == 0 {
            return false;
        }
        if gtk_text_iter_forward_char(&mut scan) == 0 {
            break;
        }
    }
    true
}
fn online() -> Option<String> {
    ipc::send("enabled").ok().filter(|s| s.starts_with("on "))
}
fn threshold(cfg: &Config) -> u32 {
    cfg.get("learning-count").parse().unwrap_or(2)
}
unsafe fn shortcut(cfg: &Config, symbol: u32, mods: u32, event: P) -> &str {
    if !cfg.hotkeys_enabled() {
        return "";
    }
    cfg.lists
        .get("hotkeys")
        .and_then(|keys| {
            keys.iter().find(|(_, value)| {
                let Ok((wanted, mask)) = config::accelerator(value) else {
                    return false;
                };
                if mask != mods {
                    return false;
                }
                if wanted == gdk_keyval_to_lower(symbol) {
                    return true;
                }
                let (mut code, mut keys, mut count) = (0, ptr::null_mut(), 0);
                let map = gdk_keymap_get_for_display(gdk_display_get_default());
                if gdk_event_get_keycode(event, &mut code) == 0
                    || gdk_keymap_get_entries_for_keyval(map, wanted, &mut keys, &mut count) == 0
                    || count <= 0
                {
                    return false;
                }
                let found = (0..count as usize)
                    .any(|i| *keys.add(i * 3) == i32::from(code) && *keys.add(i * 3 + 2) == 0);
                g_free(keys.cast());
                found
            })
        })
        .map_or("", |(name, _)| name.as_str())
}
unsafe extern "C" fn key(view: P, event: P, data: P) -> i32 {
    let ed = data.cast::<Editor>();
    (*ed).pending = None;
    if !allowed(view) {
        layout::cancel_tap();
        return 0;
    }
    let Some(cfg) = preferences() else { return 0 };
    let exclusion = excluded(view, &cfg, "exceptions");
    if exclusion == Some("all") {
        layout::cancel_tap();
        *ed = Editor::default();
        return 0;
    }
    let (mut symbol, mut state) = (0, 0);
    if gdk_event_get_keyval(event, &mut symbol) == 0 || gdk_event_get_state(event, &mut state) == 0
    {
        return 0;
    }
    if layout::press(view, event, &cfg, symbol, state) {
        return 1;
    }
    let mods = state & (1 | 4 | 8 | 1 << 26 | 1 << 27 | 1 << 28);
    let action = shortcut(&cfg, symbol, mods, event);
    if !action.is_empty() {
        (*ed).skip_word = false;
    }
    if matches!(
        action,
        "settings" | "show" | "diary-view" | "toggle-auto" | "toggle-sound"
    ) {
        return (online().is_some() && ipc::send(action).is_ok()).into();
    }
    if action == "pause" {
        return ipc::send("toggle-pause").is_ok().into();
    }
    if action.is_empty() && typing::navigate(view, ed, &cfg, symbol, mods) {
        return 0;
    }
    if entry::is_entry(view) {
        return entry::key(view, event, data);
    }
    let writable = gtk_text_view_get_editable(view) != 0;
    let boundary = matches!(symbol, 32 | 0xff0d | 0xff8d | 0xff09) && mods == 0;

    if writable && !boundary && mods == 0 && symbol < 0xff00 && exclusion.is_none() {
        (*ed).undo = None;
        if cfg.enabled("sounds") || cfg.enabled("floating") {
            ipc::event("key");
        }
    }
    if action == "search" {
        return find(view, &cfg, None, true).into();
    }
    if !writable {
        if cfg.enabled("search-typing")
            && mods & !1 == 0
            && let Some(ch) = char::from_u32(gdk_keyval_to_unicode(symbol))
            && ch.is_alphanumeric()
        {
            return find(view, &cfg, Some(ch), false).into();
        }
        return 0;
    }
    let manual = matches!(
        action,
        "convert" | "convert-word" | "convert-selection" | "case" | "translit" | "words" | "expand"
    );
    if action.is_empty() && (!boundary || exclusion.is_some()) {
        if exclusion.is_none() && mods == 0 && !(*ed).skip_word {
            (*ed).pending = typing::arm(view, symbol, &cfg);
        }
        return 0;
    }
    let Some(epoch) = online() else {
        *ed = Editor::default();
        return 0;
    };
    if !allowed(view) {
        return 0;
    }
    if (*ed).epoch != epoch {
        *ed = Editor {
            epoch: epoch.clone(),
            ..Editor::default()
        };
    }
    if !cfg.enabled("learning") || exclusion.is_some() {
        (*ed).lesson = None;
    }
    match action {
        "minimize" | "maximize" => return window_command(view, action),
        "switch" => {
            let switched =
                language().is_some_and(|lang| switch(if lang == "RU" { "EN" } else { "RU" }));
            if switched {
                (*ed).reset_word(true);
            }
            return switched.into();
        }
        "expansion-add" | "expansion-pick" => {
            templates(view, ed, action, &epoch, &cfg);
            return 1;
        }
        "diary-add" | "diary-clipboard" if exclusion.is_some() => return 0,
        "diary-add" | "diary-clipboard" | "copy-convert" | "copy-translit" | "paste-plain"
        | "history-add" | "history-pick" => {
            return clipboard(view, ed, action, &epoch, &cfg);
        }
        "accept-rule" | "reject-rule" => {
            let Some((word, n)) = (*ed).lesson.take() else {
                return 0;
            };
            if n < threshold(&cfg) {
                return 0;
            }
            if action == "accept-rule" && cfg.rule(&word).is_none() {
                let saved =
                    config::command(&["put".into(), "rules".into(), word, "keep".into()]).is_ok();
                tip(
                    view,
                    if saved {
                        "Правило сохранено"
                    } else {
                        "Не удалось сохранить правило"
                    },
                );
            }
            return 1;
        }
        _ => {}
    }
    let buf = gtk_text_view_get_buffer(view);
    let (mut a, mut z) = (Iter::default(), Iter::default());
    let selected = gtk_text_buffer_get_selection_bounds(buf, &mut a, &mut z) != 0;
    let selection = selected.then(|| cursor(buf) == gtk_text_iter_get_offset(&a));
    if (action == "convert-selection" && !selected) || (action == "convert-word" && selected) {
        tip(
            view,
            if selected {
                "Снимите выделение для исправления слова"
            } else {
                "Выделите фрагмент для исправления"
            },
        );
        return 1;
    }
    if action == "undo" {
        let Some(last) = (*ed).undo.take() else {
            return 0;
        };
        let expected = last.template.map_or(last.offset + last.tail, |t| t.0);
        if buf != last.buffer
            || selection != last.selection
            || gtk_text_iter_get_offset(&z) != expected
        {
            return 0;
        }
        if last.template.is_some() {
            gtk_text_buffer_get_iter_at_offset(buf, &mut z, last.offset);
        }
        for _ in 0..if last.template.is_none() {
            last.tail
        } else {
            0
        } {
            if gtk_text_iter_backward_char(&mut z) == 0
                || !matches!(gtk_text_iter_get_char(&z), 32 | 10 | 9)
            {
                return 0;
            }
        }
        if !selected {
            a = z;
            for _ in last.new.chars() {
                if gtk_text_iter_backward_char(&mut a) == 0 {
                    return 0;
                }
            }
        }
        if !editable(&a, &z) || selected_text(buf, &a, &z).as_ref() != Some(&last.new) {
            return 0;
        }
        let target = Target::new(view, ed, &epoch, &cfg);
        let start = gtk_text_iter_get_offset(&a);
        if target
            .replace(
                start,
                &last.new,
                &last.old,
                last.template.map_or(selection, |t| t.1),
                last.tail,
            )
            .is_err()
        {
            return 1;
        }
        if allowed(view) {
            if let Some(lang) = last.lang {
                switch(lang);
            }
            if last.learn && cfg.enabled("learning") && exclusion.is_none() {
                let word = last.old.to_lowercase();
                let n = (*ed)
                    .lesson
                    .take()
                    .filter(|(w, _)| w == &word)
                    .map_or(1, |(_, n)| n.saturating_add(1));
                (*ed).lesson = Some((word, n));
                if n >= threshold(&cfg) {
                    let keys = cfg.lists.get("hotkeys");
                    if let (Some(yes), Some(no)) = (
                        keys.and_then(|m| m.get("accept-rule")),
                        keys.and_then(|m| m.get("reject-rule")),
                    ) {
                        tip(
                            view,
                            &format!(
                                "Оставлять это слово без исправлений?\nДа — {yes}    Нет — {no}"
                            ),
                        );
                    } else {
                        tip(
                            view,
                            "Чтобы сохранить правило, назначьте клавиши\n«accept-rule» и «reject-rule» в настройках.",
                        );
                    }
                }
            }
        }
        ipc::event("undo");
        return 1;
    }
    if selected && !manual {
        return 0;
    }
    if !manual
        && let Some(last) = (*ed).undo.as_mut()
        && last.early
        && last.buffer == buf
        && cursor(buf) == last.offset
    {
        last.early = false;
        last.tail = 1;
        return 0;
    }
    if !selected && action == "words" {
        tip(view, "Выделите число или сумму в рублях");
        return 1;
    }
    let mut tail = 0;
    let mut comma = false;
    if !selected {
        if gtk_text_iter_get_char(&z) != 0
            && !char::from_u32(gtk_text_iter_get_char(&z)).is_some_and(char::is_whitespace)
        {
            return 0;
        }
        if manual {
            while tail < 32 {
                let mut prev = z;
                if gtk_text_iter_backward_char(&mut prev) == 0
                    || !matches!(gtk_text_iter_get_char(&prev), 32 | 9 | 10)
                {
                    break;
                }
                z = prev;
                tail += 1;
            }
        }
        a = z;
        if !manual && symbol == 32 && cfg.enabled("double-space") {
            let mut first = z;
            if gtk_text_iter_backward_char(&mut first) != 0 && gtk_text_iter_get_char(&first) == 32
            {
                let mut word = first;
                if gtk_text_iter_backward_char(&mut word) != 0
                    && char::from_u32(gtk_text_iter_get_char(&word))
                        .is_some_and(char::is_alphabetic)
                {
                    a = first;
                    comma = true;
                }
            }
        }
        if !comma {
            for n in 0..=128 {
                let mut prev = a;
                if gtk_text_iter_backward_char(&mut prev) == 0
                    || char::from_u32(gtk_text_iter_get_char(&prev)).is_none_or(char::is_whitespace)
                {
                    break;
                }
                if n == 128 {
                    return 0;
                }
                a = prev;
            }
        }
    }
    let Some(input) = selected_text(buf, &a, &z) else {
        return 0;
    };
    if !editable(&a, &z) {
        return 0;
    }
    let start = gtk_text_iter_get_offset(&a);
    let target = Target::new(view, ed, &epoch, &cfg);
    let before = language();
    if before.is_none() && (xdisplay().is_some() || crate::cinnamon::is_cinnamon()) && !manual {
        return 0;
    }
    let lang = before.unwrap_or("EN");
    let (out, next) = match action {
        "case" => (
            crate::transform::change_case("invert", &input).unwrap_or_default(),
            lang.into(),
        ),
        "translit" => (
            crate::transform::translit(&cfg, &input, source(&input)),
            lang.into(),
        ),
        "words" => match crate::transform::words(&input) {
            Ok(amount) => (amount, lang.into()),
            Err(e) => {
                tip(view, &e);
                return 1;
            }
        },
        _ if comma => (",".into(), lang.into()),
        _ => actions::preview(
            &cfg,
            &input,
            lang,
            matches!(action, "convert" | "convert-word" | "convert-selection"),
        ),
    };
    let expansion =
        (action.is_empty() || action == "expand") && actions::expansion(&cfg, &input, lang);
    if (action == "expand" || symbol == 0xff09) && !expansion {
        return 0;
    }
    if out == input
        || out.chars().count() > 1024
        || out.contains('\0')
        || !allowed(view)
        || gtk_text_view_get_buffer(view) != buf
    {
        return 0;
    }
    let offset = start + out.chars().count() as i32;
    let caret = expansion
        .then(|| actions::expansion_cursor(&cfg, &input, lang))
        .flatten();
    let post = if caret.is_some() { None } else { selection };
    if let Err(reason) = target.replace(
        start,
        &input,
        &out,
        post,
        caret.map_or(tail, |p| start + p - offset),
    ) {
        return (manual || matches!(reason, Interrupted::Redirected)).into();
    }
    let changed = lang != next
        && (!selected || cfg.enabled("switch-selection"))
        && allowed(view)
        && before.is_some()
        && switch(&next);
    let kind = if expansion {
        "expand"
    } else if manual {
        "convert"
    } else if comma || out.to_lowercase() == input.to_lowercase() {
        "typo"
    } else {
        "auto"
    };
    if allowed(view) && gtk_text_view_get_buffer(view) == buf {
        (*ed).undo = Some(Undo {
            buffer: buf,
            offset,
            lang: if changed { before } else { None },
            selection: post,
            template: caret.map(|p| (start + p, selection)),
            early: false,
            tail: if manual || caret.is_some() { tail } else { 1 },
            learn: kind == "auto"
                && cfg.enabled("learning")
                && input.chars().all(char::is_alphabetic)
                && input.chars().count() >= 3
                && cfg.rule(&input).is_none(),
            old: input,
            new: out,
        });
    }
    ipc::event(kind);
    if expansion && cfg.enabled("expansion-hints") && allowed(view) {
        tip(view, "Шаблон вставлен");
    }
    (manual || caret.is_some()).into()
}
