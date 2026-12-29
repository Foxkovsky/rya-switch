//! Floating indicator on compositors with zwlr_layer_shell_v1. A normal
//! Wayland toplevel can take keyboard focus even when GTK asks it not to.
#![allow(unsafe_op_in_unsafe_fn)]
use super::{Ptr, gdk_display_get_default};
use std::sync::OnceLock;

type Set = unsafe extern "C" fn(Ptr, i32);
type Edge = unsafe extern "C" fn(Ptr, i32, i32);
const LEFT: i32 = 0;
const TOP: i32 = 2;

struct Api {
    supported: unsafe extern "C" fn() -> i32,
    init: unsafe extern "C" fn(Ptr),
    anchor: Edge,
    margin: Edge,
    get_margin: unsafe extern "C" fn(Ptr, i32) -> i32,
    keyboard: Set,
    layer: Set,
}

static API: OnceLock<Option<Api>> = OnceLock::new();
unsafe fn load() -> Option<Api> {
    // Keep the handle alive for GTK's lifetime. Neither CLI-only systems nor
    // desktops without layer-shell need this optional Wayland library.
    let handle = libc::dlopen(c"libgtk-layer-shell.so.0".as_ptr(), libc::RTLD_NOW);
    if handle.is_null() {
        return None;
    }
    macro_rules! symbol {
        ($name:literal,$ty:ty) => {{
            let p = libc::dlsym(handle, $name.as_ptr());
            if p.is_null() {
                return None;
            }
            std::mem::transmute::<Ptr, $ty>(p)
        }};
    }
    Some(Api {
        supported: symbol!(c"gtk_layer_is_supported", unsafe extern "C" fn() -> i32),
        init: symbol!(c"gtk_layer_init_for_window", unsafe extern "C" fn(Ptr)),
        anchor: symbol!(c"gtk_layer_set_anchor", Edge),
        margin: symbol!(c"gtk_layer_set_margin", Edge),
        get_margin: symbol!(
            c"gtk_layer_get_margin",
            unsafe extern "C" fn(Ptr, i32) -> i32
        ),
        keyboard: symbol!(c"gtk_layer_set_keyboard_mode", Set),
        layer: symbol!(c"gtk_layer_set_layer", Set),
    })
}

pub(super) unsafe fn init(window: Ptr) -> bool {
    let Some(api) = API.get_or_init(|| load()) else {
        return false;
    };
    if (api.supported)() == 0 {
        return false;
    }
    (api.init)(window);
    (api.layer)(window, 3); // overlay
    (api.keyboard)(window, 0); // never acquire keyboard focus
    for (edge, margin) in [(LEFT, 28), (TOP, 56)] {
        (api.anchor)(window, edge, 1);
        (api.margin)(window, edge, margin);
    }
    true
}

#[link(name = "libgdk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gdk_display_get_monitor_at_window(display: Ptr, window: Ptr) -> Ptr;
    fn gdk_monitor_get_workarea(monitor: Ptr, rect: *mut [i32; 4]);
    fn gdk_window_get_width(window: Ptr) -> i32;
    fn gdk_window_get_height(window: Ptr) -> i32;
    fn gdk_event_get_coords(event: Ptr, x: *mut f64, y: *mut f64) -> i32;
    fn gdk_event_get_state(event: Ptr, mask: *mut u32) -> i32;
}

pub(super) unsafe fn coords(event: Ptr) -> Option<(i32, i32)> {
    let (mut x, mut y) = (0., 0.);
    (gdk_event_get_coords(event, &mut x, &mut y) != 0).then_some((x as i32, y as i32))
}

pub(super) unsafe fn drag(window: Ptr, event: Ptr, anchor: (i32, i32)) {
    let Some(Some(api)) = API.get() else {
        return;
    };
    let mut mask = 0;
    if gdk_event_get_state(event, &mut mask) == 0 || mask & (1 << 10) == 0 {
        return;
    }
    let Some((x, y)) = coords(event) else {
        return;
    };
    let surface = crate::gtk::gtk_widget_get_window(window);
    if surface.is_null() {
        return;
    }
    let monitor = gdk_display_get_monitor_at_window(gdk_display_get_default(), surface);
    if monitor.is_null() {
        return;
    }
    let mut rect = [0; 4];
    gdk_monitor_get_workarea(monitor, &mut rect);
    for (edge, delta, limit) in [
        (
            LEFT,
            x.saturating_sub(anchor.0),
            rect[2] - gdk_window_get_width(surface),
        ),
        (
            TOP,
            y.saturating_sub(anchor.1),
            rect[3] - gdk_window_get_height(surface),
        ),
    ] {
        let start = (api.get_margin)(window, edge);
        (api.margin)(
            window,
            edge,
            start.saturating_add(delta).clamp(0, limit.max(0)),
        );
    }
}
