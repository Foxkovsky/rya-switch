//! Cinnamon's native input-source service for a GTK Wayland client.
//! The GTK thread keeps one asynchronous proxy. Never wait for the shell on a key press.
#![allow(unsafe_op_in_unsafe_fn)]
use crate::gtk::{P, g_object_unref, g_signal_connect_data, g_timeout_add};
use std::cell::{Cell, OnceCell};
use std::ffi::{CStr, c_char};
use std::ptr::{null, null_mut};

type Str = *const c_char;
type Callback = unsafe extern "C" fn(P, P, P);
#[link(name = "libgio-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_dbus_proxy_new_for_bus(
        kind: i32,
        flags: i32,
        info: P,
        name: Str,
        path: Str,
        interface: Str,
        cancel: P,
        ready: Callback,
        data: P,
    );
    fn g_dbus_proxy_new_for_bus_finish(result: P, error: P) -> P;
    fn g_dbus_proxy_call(
        proxy: P,
        method: Str,
        args: P,
        flags: i32,
        timeout: i32,
        cancel: P,
        ready: Callback,
        data: P,
    );
    fn g_dbus_proxy_call_finish(proxy: P, result: P, error: P) -> P;
}
#[link(name = "libglib-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_variant_is_of_type(v: P, ty: Str) -> i32;
    fn g_variant_get_child_value(v: P, index: usize) -> P;
    fn g_variant_n_children(v: P) -> usize;
    fn g_variant_get_int32(v: P) -> i32;
    fn g_variant_get_boolean(v: P) -> i32;
    fn g_variant_get_string(v: P, len: P) -> Str;
    fn g_variant_unref(v: P);
    fn g_variant_new(format: Str, ...) -> P;
    #[cfg(test)]
    fn g_variant_parse(kind: Str, text: Str, limit: Str, end: P, error: P) -> P;
}

struct Value(P);
impl Drop for Value {
    fn drop(&mut self) {
        unsafe { g_variant_unref(self.0) }
    }
}
impl Value {
    unsafe fn child(&self, n: usize) -> Value {
        Value(g_variant_get_child_value(self.0, n))
    }
    unsafe fn bytes(&self) -> &[u8] {
        CStr::from_ptr(g_variant_get_string(self.0, null_mut())).to_bytes()
    }
}
#[derive(Clone, Copy, Default, PartialEq, Debug)]
struct Sources {
    current: Option<&'static str>,
    ru: Option<i32>,
    en: Option<i32>,
}

// org.Cinnamon.GetInputSources returns type, id, index, four descriptive
// strings, XKB layout, variant, preferences, duplicate number and active flag.
unsafe fn parse(value: Value) -> Option<Sources> {
    if g_variant_is_of_type(value.0, c"(a(ssisssssssib))".as_ptr()) == 0 {
        return None;
    }
    let list = value.child(0);
    let count = g_variant_n_children(list.0);
    if count > 128 {
        return None;
    }
    let mut result = Sources::default();
    for i in 0..count {
        let row = list.child(i);
        let active = g_variant_get_boolean(row.child(11).0) != 0;
        let index = g_variant_get_int32(row.child(2).0);
        if index < 0 {
            return None;
        }
        let (lang, slot) = match (row.child(0).bytes(), row.child(7).bytes()) {
            (b"xkb", b"us" | b"gb") => ("EN", &mut result.en),
            (b"xkb", b"ru") => ("RU", &mut result.ru),
            _ if active => return None,
            _ => continue,
        };
        // Do not guess which variant a user with multiple matching sources intended.
        if slot.replace(index).is_some() || active && result.current.replace(lang).is_some() {
            return None;
        }
    }
    if result.ru.is_some() && result.ru == result.en {
        return None;
    }
    result.current?;
    Some(result)
}

/// Consume the owned, non-null result of GetInputSources on the diagnostic path.
pub(crate) unsafe fn diagnostic_sources(reply: P) -> Option<(&'static str, bool)> {
    let s = parse(Value(reply))?;
    Some((s.current?, s.ru.is_some() && s.en.is_some()))
}

struct Proxy(P);
impl Drop for Proxy {
    fn drop(&mut self) {
        unsafe { g_object_unref(self.0) }
    }
}
thread_local! {
    static STARTED: Cell<bool> = const { Cell::new(false) };
    static PROXY: OnceCell<Proxy> = const { OnceCell::new() };
    static SOURCES: Cell<Option<Sources>> = const { Cell::new(None) };
    static EPOCH: Cell<usize> = const { Cell::new(0) };
    static RETRIES: Cell<u8> = const { Cell::new(0) };
    static RETRY_SCHEDULED: Cell<bool> = const { Cell::new(false) };
    // Keep the requested target until a fresh snapshot, even if its signal
    // already arrived. A rapid undo must not use the old cached source.
    static PENDING: Cell<Option<(&'static str, bool)>> = const { Cell::new(None) };
    static FAILED: Cell<bool> = const { Cell::new(false) };
    static NOTICE: Cell<Option<bool>> = const { Cell::new(None) };
}

unsafe extern "C" fn retry(_: P) -> i32 {
    RETRY_SCHEDULED.set(false);
    if RETRIES.get() != 0 {
        PROXY.with(|slot| {
            if let Some(proxy) = slot.get() {
                refresh(proxy.0);
            } else {
                STARTED.set(false);
                init();
            }
        });
    }
    0
}

unsafe fn transient_failure() {
    SOURCES.set(None);
    finish_pending(None);
    let count = RETRIES.get();
    if count < 3 && !RETRY_SCHEDULED.replace(true) {
        RETRIES.set(count + 1);
        g_timeout_add(500 << count, retry, null_mut());
    }
}

unsafe extern "C" fn loaded(proxy: P, result: P, generation: P) {
    let v = g_dbus_proxy_call_finish(proxy, result, null_mut());
    let value = (!v.is_null()).then(|| Value(v));
    if EPOCH.get() != generation as usize {
        return;
    }
    let Some(value) = value else {
        transient_failure();
        return;
    };
    RETRIES.set(0);
    let sources = parse(value);
    SOURCES.set(sources);
    finish_pending(sources.and_then(|s| s.current));
}
unsafe fn refresh(proxy: P) {
    let id = EPOCH.get().wrapping_add(1);
    EPOCH.set(id);
    g_dbus_proxy_call(
        proxy,
        c"GetInputSources".as_ptr(),
        null_mut(),
        1,
        1000,
        null_mut(),
        loaded,
        id as P,
    );
}
unsafe extern "C" fn owner(proxy: P, _: P, _: P) {
    SOURCES.set(None);
    RETRIES.set(0);
    refresh(proxy);
}
unsafe fn confirm_signal(args: P) {
    let Some((target, false)) = PENDING.get() else {
        return;
    };
    if SOURCES.get().is_none() || g_variant_is_of_type(args, c"(s)".as_ptr()) == 0 {
        return;
    }
    // A user can press Super+Space again before GetInputSources returns.
    // Cinnamon already announced the requested XKB source. A later snapshot
    // describes the user's new choice, not a failure of the first switch.
    let id = Value(g_variant_get_child_value(args, 0));
    let layout = id.bytes().split(|b| *b == b'+').next().unwrap_or_default();
    if matches!((target, layout), ("RU", b"ru") | ("EN", b"us" | b"gb")) {
        PENDING.set(Some((target, true)));
    }
}
unsafe extern "C" fn signal(proxy: P, _: Str, name: Str, args: P, _: P) {
    match CStr::from_ptr(name).to_bytes() {
        b"InputSourcesChanged" => {
            SOURCES.set(None);
            refresh(proxy);
        }
        b"CurrentInputSourceChanged" => {
            confirm_signal(args);
            refresh(proxy);
        }
        _ => {}
    }
}
unsafe extern "C" fn ready(_: P, result: P, _: P) {
    let proxy = g_dbus_proxy_new_for_bus_finish(result, null_mut());
    if proxy.is_null() {
        transient_failure();
        return;
    }
    if PROXY.with(|slot| slot.set(Proxy(proxy))).is_err() {
        return;
    }
    g_signal_connect_data(
        proxy,
        c"notify::g-name-owner".as_ptr(),
        owner as *const (),
        null_mut(),
        null(),
        0,
    );
    g_signal_connect_data(
        proxy,
        c"g-signal".as_ptr(),
        signal as *const (),
        null_mut(),
        null(),
        0,
    );
    refresh(proxy);
}

pub fn is_cinnamon() -> bool {
    std::env::var("XDG_CURRENT_DESKTOP")
        .unwrap_or_default()
        .split(':')
        .any(|s| s.eq_ignore_ascii_case("X-Cinnamon") || s.eq_ignore_ascii_case("Cinnamon"))
}
pub fn init() {
    if STARTED.replace(true) || !is_cinnamon() {
        return;
    }
    let service = c"org.Cinnamon".as_ptr();
    // G_BUS_TYPE_SESSION, DO_NOT_LOAD_PROPERTIES | DO_NOT_AUTO_START.
    unsafe {
        g_dbus_proxy_new_for_bus(
            2,
            1 | 4,
            null_mut(),
            service,
            c"/org/Cinnamon".as_ptr(),
            service,
            null_mut(),
            ready,
            null_mut(),
        );
    }
}
// An editor has its own proxy and GTK thread. Forward only the result of a
// requested change, never the source, application identity or input text.
fn finish_pending(actual: Option<&str>) {
    let Some((expected, confirmed)) = PENDING.take() else {
        return;
    };
    let failed = actual.is_none() || (!confirmed && Some(expected) != actual);
    if std::env::var("LAYOUT_SWITCHER_PID")
        .ok()
        .and_then(|v| v.parse().ok())
        == Some(std::process::id())
    {
        crate::ipc::event(if failed {
            "source-failed"
        } else {
            "source-confirmed"
        });
    } else {
        record_result(failed);
    }
}

fn record_result(failed: bool) {
    if FAILED.replace(failed) != failed {
        NOTICE.set(Some(failed));
    }
}

pub(crate) fn activation_event(cmd: &str) -> bool {
    match cmd {
        "event source-failed" => record_result(true),
        "event source-confirmed" => record_result(false),
        _ => return false,
    }
    true
}

pub(crate) fn status_suffix() -> &'static str {
    if FAILED.get() {
        " · Cinnamon не подтвердил смену раскладки"
    } else {
        ""
    }
}

pub(crate) fn activation_notice() -> Option<&'static str> {
    NOTICE.take().map(|failed| {
        if failed {
            "Cinnamon не подтвердил смену раскладки. Проверьте источники ввода."
        } else {
            "Cinnamon подтвердил смену раскладки."
        }
    })
}

pub(crate) fn has_pair() -> bool {
    SOURCES
        .get()
        .is_some_and(|s| s.ru.is_some() && s.en.is_some())
}

pub fn language() -> Option<&'static str> {
    SOURCES.get()?.current
}
unsafe extern "C" fn activated(proxy: P, result: P, _: P) {
    let v = g_dbus_proxy_call_finish(proxy, result, null_mut());
    if !v.is_null() {
        g_variant_unref(v);
    }
    refresh(proxy);
}
pub fn switch(lang: &str) -> bool {
    let Some(s) = SOURCES.get() else { return false };
    // A rapid undo must send the reverse request even if the previous
    // activation has not yet been confirmed by the shell.
    if PENDING.get().map(|(target, _)| target).or(s.current) == Some(lang) {
        return true;
    }
    let (target, index) = match lang {
        "RU" => ("RU", s.ru),
        "EN" => ("EN", s.en),
        _ => return false,
    };
    let Some(index) = index else {
        return false;
    };
    PROXY.with(|slot| {
        let Some(proxy) = slot.get() else {
            return false;
        };
        EPOCH.set(EPOCH.get().wrapping_add(1));
        PENDING.set(Some((target, false)));
        unsafe {
            // g_dbus_proxy_call consumes the floating tuple. Wait for Cinnamon
            // to confirm via CurrentInputSourceChanged or GetInputSources.
            g_dbus_proxy_call(
                proxy.0,
                c"ActivateInputSourceIndex".as_ptr(),
                g_variant_new(c"(i)".as_ptr(), index),
                1,
                1000,
                null_mut(),
                activated,
                null_mut(),
            );
        }
        true
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    fn variant(text: &str) -> Value {
        let raw = std::ffi::CString::new(text).unwrap();
        unsafe {
            let v = g_variant_parse(null(), raw.as_ptr(), null(), null_mut(), null_mut());
            assert!(!v.is_null());
            Value(v)
        }
    }
    fn sample(text: &str) -> Option<Sources> {
        unsafe { parse(variant(text)) }
    }
    #[test]
    fn manual_reversal_does_not_erase_a_confirmed_switch() {
        SOURCES.set(Some(Sources {
            current: Some("EN"),
            en: Some(0),
            ru: Some(1),
        }));
        PENDING.set(Some(("RU", false)));
        for id in ["(true,)", "('de',)", "('us',)"] {
            unsafe { confirm_signal(variant(id).0) }
            assert_eq!(PENDING.get(), Some(("RU", false)));
        }
        unsafe {
            confirm_signal(variant("('ru+phonetic',)").0);
            confirm_signal(variant("('us',)").0);
        }
        assert_eq!(PENDING.get(), Some(("RU", true)));
        finish_pending(Some("EN"));
        assert!(status_suffix().is_empty());
        PENDING.set(Some(("RU", false)));
        finish_pending(Some("EN"));
        assert!(!status_suffix().is_empty());
    }
    #[test]
    fn reading_a_warning_does_not_clear_the_status() {
        assert!(activation_event("event source-failed"));
        assert!(activation_notice().is_some());
        assert!(activation_notice().is_none());
        assert!(!status_suffix().is_empty());
        assert!(!activation_event("event auto"));
        assert!(!status_suffix().is_empty());
        assert!(activation_event("event source-confirmed"));
        assert!(status_suffix().is_empty());
        assert!(activation_notice().is_some());
        assert!(activation_notice().is_none());
    }

    #[test]
    fn uses_actual_indices_and_checks_the_active_source() {
        let input = "([('xkb','ru',4,'','','','','ru','','',0,false),('xkb','us',2,'','','','','us','','',0,true)],)";
        assert_eq!(
            sample(input),
            Some(Sources {
                current: Some("EN"),
                ru: Some(4),
                en: Some(2)
            })
        );
        assert_eq!(sample(&input.replace("true", "false")), None);
        assert_eq!(sample(&input.replace("false", "true")), None);
        assert_eq!(sample(&input.replace("'us'", "'de'")), None);
        assert_eq!(sample(&input.replace("'ru'", "'gb'")), None);
        assert_eq!(sample(&input.replace("'xkb'", "'ibus'")), None);
        assert_eq!(sample(&input.replace(",4,", ",2,")), None);
        assert_eq!(sample("(true,)"), None);
    }
}
