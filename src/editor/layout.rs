//! Focus memory and opt-in key gestures, confined to a connected GTK text widget.
//! No X grabs, synthetic OS input, lock-state changes, or persistent app identifiers.
use super::*;
use std::cell::Cell;
use std::time::{Duration, Instant};

const TAP_MS: u32 = 250;
const SHIFT: u32 = 1;
const LOCK: u32 = 2;
const CHORD: u32 = SHIFT | 4 | 8 | 64 | 128 | (7 << 26);
const CAPS: u32 = 0xffe5;
const SCROLL: u32 = 0xff14;

#[link(name = "libgdk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gdk_event_get_time(event: P) -> u32;
    fn gdk_event_copy(event: P) -> P;
    fn gdk_event_free(event: P);
    fn gdk_keyval_to_upper(symbol: u32) -> u32;
}
#[link(name = "libgtk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gtk_widget_get_toplevel(w: P) -> P;
    fn gtk_widget_event(w: P, event: P) -> i32;
}
#[link(name = "libgobject-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_object_ref(o: P) -> P;
    fn g_object_set_data(w: P, key: *const c_char, data: P);
}

struct Focus {
    view: P,
    epoch: String,
    global: bool,
    pending: bool,
}

struct Tap {
    view: P,
    symbol: u32,
    started: Instant,
    time: u32,
    epoch: String,
    action: String,
    language: &'static str,
}

thread_local! {
    static FOCUS: RefCell<Option<Focus>> = const { RefCell::new(None) };
    static APP: RefCell<Option<(String, &'static str)>> = const { RefCell::new(None) };
    static TAP: RefCell<Option<Tap>> = const { RefCell::new(None) };
    static SCROLL_EPOCH: RefCell<Option<String>> = const { RefCell::new(None) };
    static REPLAY: Cell<bool> = const { Cell::new(false) };
}

unsafe fn usable(view: P, cfg: &Config) -> bool {
    gtk_widget_get_mapped(view) != 0
        && gtk_widget_has_focus(view) != 0
        && allowed(view)
        && (entry::is_entry(view) || gtk_text_view_get_editable(view) != 0)
        && excluded(view, cfg, "exceptions").is_none()
}

fn mode(cfg: &Config) -> Option<bool> {
    match cfg.get("language") {
        "app" => Some(false),
        "global" => Some(true),
        _ => None,
    }
}

pub(super) fn cancel_tap() {
    TAP.replace(None);
}

pub(super) unsafe fn changed(view: P) {
    cancel_tap();
    FOCUS.with_borrow_mut(|f| {
        if f.as_ref().is_some_and(|item| item.view == view) {
            *f = None;
        }
    });
    // Saving a document in Xed temporarily changes editability without
    // refocusing it. Re-arm capture only; never restore in a notify handler.
    if gtk_widget_has_focus(view) != 0
        && let Some(cfg) = preferences()
    {
        remember_on_blur(view, &cfg, false);
    }
}

pub(super) unsafe fn blur(view: P) {
    cancel_tap();
    let Some(focus) = FOCUS.with_borrow_mut(|f| {
        if f.as_ref().is_some_and(|item| item.view == view) {
            f.take()
        } else {
            None
        }
    }) else {
        return;
    };
    let Some(cfg) = preferences() else { return };
    if mode(&cfg) != Some(focus.global)
        || excluded(view, &cfg, "exceptions").is_some()
        || online().as_deref() != Some(&focus.epoch)
    {
        return;
    }
    let Some(lang) = language() else { return };
    if focus.global {
        let _ = ipc::send(&format!("shared-layout {lang} {}", focus.epoch));
    } else {
        APP.replace(Some((focus.epoch, lang)));
    }
}

// A top-level accelerator can consume the chord before its child sees it.
// This local observer only cancels a tap. It never reads the key or its text.
unsafe extern "C" fn chord(_: P, event: P, _: P) -> i32 {
    if matches!(gdk_event_get_event_type(event), 4 | 8) {
        cancel_tap();
    }
    0
}

pub(super) unsafe fn focus(view: P) {
    cancel_tap();
    let Some(cfg) = preferences() else { return };
    if !usable(view, &cfg) {
        return;
    }
    let top = gtk_widget_get_toplevel(view);
    let tag = c"layout-switcher-chords".as_ptr();
    if !top.is_null() && g_object_get_data(top, tag).is_null() {
        g_signal_connect_data(
            top,
            c"event".as_ptr(),
            chord as *const (),
            ptr::null_mut(),
            ptr::null(),
            0,
        );
        g_object_set_data(top, tag, top);
    }
    remember_on_blur(view, &cfg, true);
}

unsafe fn remember_on_blur(view: P, cfg: &Config, pending: bool) {
    let Some(global) = mode(cfg) else {
        APP.replace(None);
        return;
    };
    if !usable(view, cfg) {
        return;
    }
    let Some(epoch) = online() else { return };
    FOCUS.replace(Some(Focus {
        view,
        epoch,
        global,
        pending,
    }));
    if !pending {
        return;
    }
    // A native Wayland editor receives its first source list asynchronously.
    // Wait only on focus, never on a key press. Every retry revalidates focus.
    let pending = Box::new(Restore {
        view: g_object_ref(view),
        tries: 0,
    });
    g_timeout_add(20, restore, Box::into_raw(pending).cast());
}

struct Restore {
    view: P,
    tries: u8,
}

unsafe extern "C" fn restore(data: P) -> i32 {
    let pending = &mut *data.cast::<Restore>();
    let view = pending.view;
    if let Some((epoch, global)) = FOCUS.with_borrow(|f| {
        f.as_ref()
            .filter(|f| f.view == view && f.pending)
            .map(|f| (f.epoch.clone(), f.global))
    }) && let Some(cfg) = preferences()
        && mode(&cfg) == Some(global)
        && usable(view, &cfg)
    {
        let current = language();
        if current.is_none() && xdisplay().is_none() && pending.tries < 8 {
            pending.tries += 1;
            return 1;
        }
        if let Some(current) = current
            && online().as_deref() == Some(&epoch)
        {
            let saved = if global {
                ipc::send(&format!("shared-layout get {epoch}")).ok()
            } else {
                APP.with_borrow(|m| {
                    m.as_ref()
                        .filter(|(s, _)| *s == epoch)
                        .map(|(_, l)| l.to_string())
                })
            };
            if let Some(lang @ ("EN" | "RU")) = saved.as_deref()
                && lang != current
                && usable(view, &cfg)
            {
                switch(lang);
            }
        }
    }
    g_object_unref(view);
    drop(Box::from_raw(data.cast::<Restore>()));
    0
}

fn binding(cfg: &Config, symbol: u32) -> &str {
    let key = match symbol {
        0xffe1 => "tap-shift-left",
        0xffe2 => "tap-shift-right",
        0xffe3 => "tap-ctrl-left",
        0xffe4 => "tap-ctrl-right",
        0xffe9 => "tap-alt-left",
        0xffea => "tap-alt-right",
        CAPS if matches!(cfg.get("caps-action"), "ru" | "en" | "toggle") => "caps-action",
        SCROLL if cfg.get("caps-action") == "scroll" => "caps-action",
        _ => return "off",
    };
    cfg.get(key)
}

pub(super) unsafe fn press(view: P, event: P, cfg: &Config, symbol: u32, state: u32) -> bool {
    if REPLAY.get() {
        return false;
    }
    cancel_tap();
    // Do not change the layout under a user who has already started typing.
    FOCUS.with_borrow_mut(|f| {
        if let Some(item) = f {
            item.pending = false;
        }
    });
    let action = binding(cfg, symbol);
    if !cfg.hotkeys_enabled() {
        SCROLL_EPOCH.replace(None);
        return false;
    }
    if cfg.get("caps-action") != "scroll" {
        SCROLL_EPOCH.replace(None);
    }
    if action != "off"
        && state & CHORD == 0
        && usable(view, cfg)
        && let Some(epoch) = online()
        && let Some(language) = language()
    {
        TAP.replace(Some(Tap {
            view,
            symbol,
            started: Instant::now(),
            time: gdk_event_get_time(event),
            epoch,
            action: action.to_string(),
            language,
        }));
        return false; // Preserve ordinary shortcuts and native modifier handling.
    }
    if cfg.get("caps-action") == "system"
        || state & (CHORD & !SHIFT) != 0
        || (state & LOCK == 0 && SCROLL_EPOCH.with_borrow(Option::is_none))
        || gdk_keyval_to_lower(symbol) == gdk_keyval_to_upper(symbol)
        || !usable(view, cfg)
        || language().is_none()
    {
        return false;
    }
    let Some(epoch) = online() else {
        SCROLL_EPOCH.replace(None);
        return false;
    };
    let local_caps = SCROLL_EPOCH.with_borrow_mut(|s| {
        if s.as_ref() == Some(&epoch) {
            true
        } else {
            *s = None;
            false
        }
    });
    let key = if (state & SHIFT != 0) ^ local_caps {
        gdk_keyval_to_upper(symbol)
    } else {
        gdk_keyval_to_lower(symbol)
    };
    if key == symbol {
        return false;
    }
    // GTK 3's public GdkEventKey prefix. Change only a private event copy,
    // preserving the IM context, selection, tags and native undo behavior.
    #[repr(C)]
    struct KeyPrefix {
        kind: i32,
        window: P,
        send_event: i8,
        time: u32,
        state: u32,
        keyval: u32,
    }
    let copy = gdk_event_copy(event);
    if copy.is_null() {
        return false;
    }
    (*copy.cast::<KeyPrefix>()).keyval = key;
    (*copy.cast::<KeyPrefix>()).state = state & !LOCK;
    REPLAY.set(true);
    gtk_widget_event(view, copy);
    REPLAY.set(false);
    gdk_event_free(copy);
    true
}

pub(super) unsafe extern "C" fn release(view: P, event: P, data: P) -> i32 {
    let Some(tap) = TAP.take() else { return 0 };
    let mut symbol = 0;
    let end = gdk_event_get_time(event);
    if tap.view != view
        || gdk_event_get_keyval(event, &mut symbol) == 0
        || symbol != tap.symbol
        || tap.started.elapsed() > Duration::from_millis(TAP_MS.into())
        || (tap.time != 0 && end != 0 && end.wrapping_sub(tap.time) > TAP_MS)
    {
        return 0;
    }
    let Some(cfg) = preferences() else { return 0 };
    if !cfg.hotkeys_enabled()
        || binding(&cfg, symbol) != tap.action
        || !usable(view, &cfg)
        || online().as_deref() != Some(&tap.epoch)
        || language() != Some(tap.language)
    {
        return 0;
    }
    let lang = match tap.action.as_str() {
        "en" => "EN",
        "ru" => "RU",
        "toggle" => {
            if tap.language == "EN" {
                "RU"
            } else {
                "EN"
            }
        }
        "scroll" => {
            if SCROLL_EPOCH.take().as_ref() != Some(&tap.epoch) {
                SCROLL_EPOCH.replace(Some(tap.epoch));
            }
            return 0;
        }
        _ => return 0,
    };
    if lang != tap.language && switch(lang) {
        (*data.cast::<Editor>()).reset_word(true);
    }
    0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn taps_are_independent_and_opt_in() {
        let mut cfg = Config::default();
        for key in [0xffe1, 0xffe2, 0xffe3, 0xffe4, 0xffe9, 0xffea, CAPS, SCROLL] {
            assert_eq!(binding(&cfg, key), "off");
        }
        cfg.options.insert("tap-shift-right".into(), "ru".into());
        cfg.options.insert("tap-ctrl-left".into(), "toggle".into());
        cfg.options.insert("caps-action".into(), "scroll".into());
        assert_eq!(binding(&cfg, 0xffe1), "off");
        assert_eq!(binding(&cfg, 0xffe2), "ru");
        assert_eq!(binding(&cfg, 0xffe3), "toggle");
        assert_eq!(binding(&cfg, 0xffe4), "off");
        assert_eq!(binding(&cfg, 0xfe03), "off"); // ISO_Level3_Shift, not Alt_R.
        assert_eq!(binding(&cfg, CAPS), "off");
        assert_eq!(binding(&cfg, SCROLL), "scroll");
    }

    #[test]
    fn shared_language_is_limited_to_the_running_session_and_pair() {
        let call = |value: &str, paused, epoch| {
            let session = ipc::enabled(false, 7);
            ipc::shared_layout(&format!("shared-layout {value} {session}"), paused, epoch)
        };
        assert_eq!(call("RU", false, 7), "ok");
        assert_eq!(call("get", false, 7), "RU");
        assert_eq!(call("EN", true, 7), "off");
        assert_eq!(call("de", false, 7), "off");
        assert_eq!(call("get", false, 7), "RU");
        assert_eq!(call("get", false, 8), "off");
        assert_eq!(
            ipc::shared_layout(
                &format!("shared-layout get {}", ipc::enabled(false, 8)),
                false,
                8
            ),
            "off"
        );
    }
}
