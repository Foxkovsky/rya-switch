//! Read-only probes for the standalone doctor command. Never try to activate a source.
use crate::gtk::{self, P};
use std::ffi::c_char;
use std::ptr::{null, null_mut};

type Str = *const c_char;

#[link(name = "libgdk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gdk_wayland_display_get_type() -> usize;
}
#[link(name = "libgio-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_bus_get_sync(kind: i32, cancel: P, error: P) -> P;
    fn g_dbus_connection_call_sync(
        connection: P,
        name: Str,
        path: Str,
        interface: Str,
        method: Str,
        args: P,
        reply_type: Str,
        flags: i32,
        timeout_ms: i32,
        cancel: P,
        error: *mut P,
    ) -> P;
    fn g_dbus_error_quark() -> u32;
    fn g_io_error_quark() -> u32;
}
#[link(name = "libglib-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_error_matches(error: P, domain: u32, code: i32) -> i32;
    fn g_error_free(error: P);
}

const UNKNOWN: &str = "раскладка не распознана или источники неоднозначны";

// Classify by GLib's error domain, independently of locale. Never print bus addresses.
unsafe fn failure(error: P, fallback: &'static str) -> &'static str {
    if error.is_null() {
        return fallback;
    }
    const ACCESS_DENIED: i32 = 9;
    const AUTH_FAILED: i32 = 10;
    const PERMISSION_DENIED: i32 = 14;
    unsafe {
        let denied = g_error_matches(error, g_dbus_error_quark(), ACCESS_DENIED) != 0
            || g_error_matches(error, g_dbus_error_quark(), AUTH_FAILED) != 0
            || g_error_matches(error, g_io_error_quark(), PERMISSION_DENIED) != 0;
        g_error_free(error);
        if denied {
            "отказано в доступе через D-Bus"
        } else {
            fallback
        }
    }
}

fn cinnamon() -> Result<(&'static str, bool), &'static str> {
    const SESSION_BUS: i32 = 2;
    const NO_AUTO_START: i32 = 1;
    let mut error: P = null_mut();
    let service = c"org.Cinnamon".as_ptr();
    // SAFETY: this CLI owns the bus reference, the returned GError (on failure)
    // and the non-null GVariant consumed by diagnostic_sources (on success).
    unsafe {
        let bus = g_bus_get_sync(SESSION_BUS, null_mut(), (&raw mut error).cast());
        if bus.is_null() {
            return Err(failure(error, "шина D-Bus недоступна"));
        }
        let reply = g_dbus_connection_call_sync(
            bus,
            service,
            c"/org/Cinnamon".as_ptr(),
            service,
            c"GetInputSources".as_ptr(),
            null_mut(),
            null(),
            NO_AUTO_START,
            1000,
            null_mut(),
            &raw mut error,
        );
        gtk::g_object_unref(bus);
        if reply.is_null() {
            return Err(failure(error, "нет ответа от org.Cinnamon.GetInputSources"));
        }
        crate::cinnamon::diagnostic_sources(reply).ok_or(UNKNOWN)
    }
}

pub(super) fn describe() -> String {
    // Identify the backend GTK actually opened. A Wayland login can run X11 clients.
    let display = unsafe { gtk::gdk_display_get_default() };
    let (backend, sources) = if !display.is_null()
        && unsafe { gtk::g_type_check_instance_is_a(display, gtk::gdk_x11_display_get_type()) } != 0
    {
        let label = if std::env::var("XDG_SESSION_TYPE").as_deref() == Ok("wayland") {
            "X11 · XKB в сессии Wayland (только группы X11)"
        } else {
            "X11 · XKB"
        };
        (label, crate::editor::diagnostic_x11().ok_or(UNKNOWN))
    } else if !display.is_null()
        && unsafe { gtk::g_type_check_instance_is_a(display, gdk_wayland_display_get_type()) } != 0
    {
        if crate::cinnamon::is_cinnamon() {
            ("Wayland · Cinnamon · D-Bus", cinnamon())
        } else {
            ("Wayland", Err("источники поддерживаются только в Cinnamon"))
        }
    } else {
        ("Неизвестный дисплей", Err("чтение не поддерживается"))
    };
    let status = match sources {
        Ok((lang, true)) => format!(
            "Активная раскладка — {lang}. Поддерживается запрос смены EN ↔ RU. Право на смену не проверялось."
        ),
        Ok((lang, false)) => {
            format!("Активная раскладка — {lang}. Смена EN ↔ RU недоступна — нет пары EN и RU.")
        }
        Err(reason) => format!("Чтение источника — {reason}, переключение недоступно."),
    };
    format!(
        "{backend}\n{status}\nПравка текста — в подключённом редакторе GTK 3 или через системный ввод IBus в совместимом поле. Проверьте set system-input и status."
    )
}
