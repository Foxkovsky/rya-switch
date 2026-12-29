//! GTK 3 desktop integration. All objects in Tray belong to the GTK main context.
mod layer;
mod sni;
mod sound;
use crate::config::Config;
use crate::gtk::{
    g_object_unref, g_signal_connect_data, gdk_display_get_default, gtk_container_add,
    gtk_container_set_border_width, gtk_label_new, gtk_widget_set_tooltip_text,
    gtk_widget_show_all, gtk_window_new, gtk_window_set_title,
};
pub use sound::{play, preview, preview_cli};

/// Only these events may leave the process via desktop notifications.
#[derive(Clone, Copy)]
pub enum Notice {
    Corrected,
    Paused,
    Resumed,
    BadProfile,
}
use std::cell::{Cell, RefCell};
use std::collections::VecDeque;
use std::ffi::{CString, c_char, c_void};
use std::ptr::null_mut;
use std::rc::Rc;
use std::time::{Duration, Instant};

type Ptr = *mut c_void;
type Str = *const c_char;
#[link(name = "libgtk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gtk_status_icon_new() -> Ptr;
    fn gtk_status_icon_is_embedded(icon: Ptr) -> i32;
    fn gtk_status_icon_set_visible(icon: Ptr, visible: i32);
    fn gtk_status_icon_set_from_pixbuf(icon: Ptr, pixbuf: Ptr);
    fn gtk_status_icon_set_tooltip_text(icon: Ptr, text: Str);
    fn gtk_status_icon_position_menu(
        menu: Ptr,
        x: *mut i32,
        y: *mut i32,
        push: *mut i32,
        data: Ptr,
    );
    fn gtk_menu_new() -> Ptr;
    fn gtk_menu_item_new_with_label(label: Str) -> Ptr;
    fn gtk_menu_item_set_label(item: Ptr, label: Str);
    fn gtk_menu_shell_append(menu: Ptr, item: Ptr);
    fn gtk_menu_popup(
        menu: Ptr,
        shell: Ptr,
        item: Ptr,
        position: unsafe extern "C" fn(Ptr, *mut i32, *mut i32, *mut i32, Ptr),
        data: Ptr,
        button: u32,
        time: u32,
    );
    fn gtk_window_set_decorated(win: Ptr, value: i32);
    fn gtk_window_set_resizable(win: Ptr, value: i32);
    fn gtk_window_set_keep_above(win: Ptr, value: i32);
    fn gtk_window_set_accept_focus(win: Ptr, value: i32);
    fn gtk_window_set_focus_on_map(win: Ptr, value: i32);
    fn gtk_window_set_skip_taskbar_hint(win: Ptr, value: i32);
    fn gtk_window_set_skip_pager_hint(win: Ptr, value: i32);
    fn gtk_window_begin_move_drag(win: Ptr, button: i32, x: i32, y: i32, time: u32);
    fn gtk_event_box_new() -> Ptr;
    fn gtk_label_set_markup(label: Ptr, markup: Str);
    fn gtk_widget_set_visible(widget: Ptr, visible: i32);
    fn gtk_widget_hide_on_delete(widget: Ptr) -> i32;
    fn gtk_widget_destroy(widget: Ptr);
}
#[link(name = "libgdk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gdk_event_get_button(event: Ptr, button: *mut u32) -> i32;
    fn gdk_event_get_root_coords(event: Ptr, x: *mut f64, y: *mut f64) -> i32;
    fn gdk_event_get_time(event: Ptr) -> u32;
}
#[link(
    name = "libgdk_pixbuf-2.0.so.0",
    kind = "dylib",
    modifiers = "+verbatim"
)]
unsafe extern "C" {
    fn gdk_pixbuf_new_from_bytes(
        bytes: Ptr,
        space: i32,
        alpha: i32,
        bits: i32,
        w: i32,
        h: i32,
        stride: i32,
    ) -> Ptr;
}
#[link(name = "libgobject-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_object_ref_sink(object: Ptr) -> Ptr;
    fn g_type_name_from_instance(object: Ptr) -> Str;
}
#[link(name = "libglib-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_bytes_new(data: *const u8, len: usize) -> Ptr;
    fn g_bytes_unref(data: Ptr);
}

#[derive(Clone, Copy, PartialEq, Eq, Default)]
struct State {
    layout: &'static str,
    paused: bool,
    auto: bool,
    sound: bool,
    flags: bool,
    british: bool,
    pinned: bool,
}

impl State {
    fn menu(self) -> [(&'static str, &'static str); 8] {
        [
            ("show", "Открыть Layout Switcher"),
            ("settings", "Настройки…"),
            ("toggle-layout", "Сменить раскладку"),
            (
                "toggle-auto",
                if self.auto {
                    "Отключить автоисправление"
                } else {
                    "Включить автоисправление"
                },
            ),
            (
                "toggle-sound",
                if self.sound {
                    "Выключить звуки"
                } else {
                    "Включить звуки"
                },
            ),
            ("search", "Поиск…"),
            if self.paused {
                ("resume", "Возобновить")
            } else {
                ("pause", "Приостановить")
            },
            ("stop", "Выход"),
        ]
    }
    fn title(self) -> String {
        let run = if self.paused {
            "Пауза"
        } else {
            "Работает"
        };
        let auto = if self.auto { "вкл." } else { "выкл." };
        format!(
            "Layout Switcher · {} · {run} · Автоисправление {auto}",
            self.layout
        )
    }
    fn glyph(self) -> &'static str {
        match (self.layout, self.flags) {
            ("RU", true) => "🇷🇺",
            ("EN", true) if self.british => "🇬🇧",
            ("EN", true) => "🇺🇸",
            _ => self.layout,
        }
    }

    // RGBA, 32 × 32. The bottom row distinguishes run/pause and manual/automatic
    // independently of color. No reliance on a font on the panel host.
    fn pixels(self) -> [u8; 4096] {
        let mut bytes = [0; 4096];
        let white = [247, 250, 255, 255];
        let ink = [20, 41, 59, 255];
        let accent = if self.paused {
            [255, 184, 100, 255]
        } else {
            [104, 235, 201, 255]
        };
        let letters = match self.layout {
            "RU" => [[30, 17, 17, 30, 20, 18, 17], [17, 17, 17, 17, 17, 17, 14]],
            "EN" => [[31, 16, 16, 30, 16, 16, 31], [17, 25, 25, 21, 19, 19, 17]],
            _ => [[0, 0, 0, 31, 0, 0, 0]; 2],
        };
        for y in 0usize..32 {
            for x in 0usize..32 {
                if x.min(31 - x) + y.min(31 - y) < 3 {
                    continue;
                }
                let mut color = ink;
                if (3..=28).contains(&x) && (3..17).contains(&y) {
                    let (u, v) = (x - 3, y - 3);
                    let red = [213, 51, 60, 255];
                    let blue = [39, 88, 175, 255];
                    color = match (self.flags, self.layout) {
                        (true, "RU") => [white, blue, red][v * 3 / 14],
                        (true, "EN") if self.british => {
                            let axis = (2 * u).abs_diff(25).min((2 * v).abs_diff(13));
                            let diagonal = (u * 13)
                                .abs_diff(v * 25)
                                .min((u * 13).abs_diff((13 - v) * 25));
                            if axis <= 1 || (axis > 3 && diagonal <= 9) {
                                red
                            } else if axis <= 3 || diagonal <= 26 {
                                white
                            } else {
                                blue
                            }
                        }
                        (true, "EN") if v < 8 && u < 11 => {
                            if u % 3 == 2 && v % 3 == 2 {
                                white
                            } else {
                                blue
                            }
                        }
                        (true, "EN") => {
                            if v % 2 == 0 {
                                red
                            } else {
                                white
                            }
                        }
                        _ if u % 14 < 10 && letters[u / 14][v / 2] & (16 >> (u % 14 / 2)) != 0 => {
                            white
                        }
                        _ => ink,
                    }
                } else if (20..29).contains(&y) {
                    let row = y - 20;
                    let play = if self.paused {
                        (4..7).contains(&x) || (9..12).contains(&x)
                    } else {
                        (4..=12 - row.abs_diff(4) * 2).contains(&x)
                    };
                    let mode = if self.auto {
                        (19..28).contains(&x)
                            && (row == 4 || x == 23 || x - 19 == row || 27 - x == row)
                    } else {
                        (19..28).contains(&x) && (23..26).contains(&y)
                    };
                    if play || mode {
                        color = accent;
                    }
                }
                let pos = 4 * (y * 32 + x);
                bytes[pos..pos + 4].copy_from_slice(&color);
            }
        }
        bytes
    }
}

#[derive(Default)]
struct Shared {
    state: Cell<State>,
    layered: Cell<bool>,
    drag: Cell<Option<(i32, i32)>>,
    queue: RefCell<VecDeque<String>>,
    registered: Cell<bool>,
    generation: Cell<u64>,
    revision: Cell<u32>,
}
impl Shared {
    fn push(&self, cmd: &str) {
        let mut q = self.queue.borrow_mut();
        if q.len() < 32 {
            q.push_back(cmd.into());
        }
    }
}
struct Hook {
    shared: Rc<Shared>,
    menu: Ptr,
    window: Ptr,
    item: usize,
}
unsafe extern "C" fn release_hook(ptr: Ptr, _: Ptr) {
    unsafe { drop(Box::from_raw(ptr.cast::<Hook>())) }
}
unsafe extern "C" fn activated(_: Ptr, ptr: Ptr) {
    let hook = unsafe { &*ptr.cast::<Hook>() };
    hook.shared
        .push(hook.shared.state.get().menu()[hook.item].0);
}
unsafe extern "C" fn popup(icon: Ptr, button: u32, time: u32, ptr: Ptr) {
    let hook = unsafe { &*ptr.cast::<Hook>() };
    unsafe {
        gtk_menu_popup(
            hook.menu,
            null_mut(),
            null_mut(),
            gtk_status_icon_position_menu,
            icon,
            button,
            time,
        )
    }
}
unsafe extern "C" fn moved(_: Ptr, event: Ptr, ptr: Ptr) -> i32 {
    let hook = unsafe { &*ptr.cast::<Hook>() };
    if let Some(anchor) = hook.shared.drag.get()
        && !hook.shared.state.get().pinned
    {
        unsafe {
            layer::drag(hook.window, event, anchor);
        }
    }
    1
}
unsafe extern "C" fn released(_: Ptr, _: Ptr, ptr: Ptr) -> i32 {
    let hook = unsafe { &*ptr.cast::<Hook>() };
    hook.shared.drag.set(None);
    1
}
unsafe extern "C" fn clicked(_: Ptr, event: Ptr, ptr: Ptr) -> i32 {
    let hook = unsafe { &*ptr.cast::<Hook>() };
    let (mut button, mut x, mut y) = (0, 0., 0.);
    unsafe {
        gdk_event_get_button(event, &mut button);
        match button {
            1 => hook.shared.push("toggle-layout"),
            3 if !hook.shared.state.get().pinned => {
                if hook.shared.layered.get() {
                    hook.shared.drag.set(layer::coords(event));
                    return 1;
                }
                gdk_event_get_root_coords(event, &mut x, &mut y);
                gtk_window_begin_move_drag(
                    hook.window,
                    3,
                    x as i32,
                    y as i32,
                    gdk_event_get_time(event),
                );
            }
            _ => {}
        }
    }
    1
}

pub struct Tray {
    shared: Rc<Shared>,
    sni: Option<sni::Item>,
    icon: Ptr,
    menu: Ptr,
    items: Vec<Ptr>,
    window: Ptr,
    label: Ptr,
    hide_at: Option<Instant>,
    floating: bool,
    autohide: bool,
}

impl Tray {
    /// Construct once after gtk_init on the GTK thread.
    pub fn new() -> Self {
        let shared = Rc::new(Shared::default());
        unsafe {
            let menu = g_object_ref_sink(gtk_menu_new());
            let window = gtk_window_new(0);
            let hook = |widget: Ptr, signal: &std::ffi::CStr, callback: Ptr, item: usize| {
                let data = Box::new(Hook {
                    shared: shared.clone(),
                    menu,
                    window,
                    item,
                });
                g_signal_connect_data(
                    widget,
                    signal.as_ptr(),
                    callback.cast(),
                    Box::into_raw(data).cast(),
                    release_hook as *const (),
                    0,
                );
            };
            let mut items = Vec::new();
            for index in 0..State::default().menu().len() {
                let item = gtk_menu_item_new_with_label(c"".as_ptr());
                hook(item, c"activate", activated as Ptr, index);
                gtk_menu_shell_append(menu, item);
                items.push(item);
            }
            gtk_widget_show_all(menu);
            let display = gdk_display_get_default();
            let icon = if !display.is_null()
                && std::ffi::CStr::from_ptr(g_type_name_from_instance(display)).to_bytes()
                    == b"GdkX11Display"
            {
                let icon = gtk_status_icon_new();
                hook(icon, c"activate", activated as Ptr, 0);
                hook(icon, c"popup-menu", popup as Ptr, 0);
                icon
            } else {
                null_mut()
            };
            gtk_window_set_title(window, c"Layout Switcher · Индикатор".as_ptr());
            gtk_window_set_decorated(window, 0);
            gtk_window_set_resizable(window, 0);
            gtk_window_set_keep_above(window, 1);
            gtk_window_set_accept_focus(window, 0);
            gtk_window_set_focus_on_map(window, 0);
            gtk_window_set_skip_taskbar_hint(window, 1);
            gtk_window_set_skip_pager_hint(window, 1);
            g_signal_connect_data(
                window,
                c"delete-event".as_ptr(),
                gtk_widget_hide_on_delete as *const (),
                null_mut(),
                std::ptr::null(),
                0,
            );
            let event_box = gtk_event_box_new();
            if icon.is_null() && layer::init(window) {
                shared.layered.set(true);
                crate::gtk::gtk_widget_add_events(event_box, (1 << 7) | (1 << 9));
                hook(event_box, c"motion-notify-event", moved as Ptr, 0);
                hook(event_box, c"button-release-event", released as Ptr, 0);
            }
            let label = gtk_label_new(c"".as_ptr());
            gtk_container_set_border_width(event_box, 9);
            gtk_container_add(event_box, label);
            gtk_container_add(window, event_box);
            gtk_widget_show_all(event_box);
            hook(event_box, c"button-press-event", clicked as Ptr, 0);
            let sni = sni::Item::new(&shared);
            Self {
                shared,
                sni,
                icon,
                menu,
                items,
                window,
                label,
                hide_at: None,
                floating: false,
                autohide: false,
            }
        }
    }

    pub fn notify(&self, event: Notice) {
        if let Some(item) = &self.sni {
            item.notify(event);
        }
    }

    pub fn can_float(&self) -> bool {
        !self.icon.is_null() || self.shared.layered.get()
    }

    pub fn available(&self) -> bool {
        self.shared.registered.get()
            || (!self.icon.is_null() && unsafe { gtk_status_icon_is_embedded(self.icon) != 0 })
    }

    pub fn poll(&mut self) -> Option<String> {
        self.shared.queue.borrow_mut().pop_front()
    }

    pub fn key_activity(&mut self) {
        if self.hide_at.is_some_and(|until| until > Instant::now()) {
            self.hide_at = Some(Instant::now() + Duration::from_secs(2));
        }
    }

    pub fn update(&mut self, cfg: &Config, paused: bool, layout: &str) {
        let state = State {
            layout: match layout {
                "RU" => "RU",
                "EN" => "EN",
                _ => "—",
            },
            paused,
            auto: cfg.enabled("auto"),
            sound: cfg.enabled("sounds"),
            flags: cfg.get("indicator") == "flags",
            british: cfg.get("layout-en") == "gb",
            pinned: cfg.enabled("pinned"),
        };
        let previous = self.shared.state.replace(state);
        // Do not map a focus-stealing Wayland toplevel as a substitute.
        let floating = cfg.enabled("floating") && self.can_float();
        let autohide = cfg.enabled("autohide");
        if previous.layout != state.layout || floating != self.floating || self.autohide != autohide
        {
            self.hide_at = Some(Instant::now() + Duration::from_secs(2));
        }
        self.floating = floating;
        self.autohide = autohide;
        unsafe {
            let show =
                floating && (!autohide || self.hide_at.is_some_and(|at| at > Instant::now()));
            gtk_widget_set_visible(self.window, i32::from(show));
            if !self.icon.is_null() {
                gtk_status_icon_set_visible(self.icon, i32::from(!self.shared.registered.get()));
            }
            if state == previous {
                return;
            }
            for (&item, (_, label)) in self.items.iter().zip(state.menu()) {
                gtk_menu_item_set_label(item, CString::new(label).unwrap().as_ptr());
            }
            let title = CString::new(state.title()).unwrap();
            if !self.icon.is_null() {
                let bytes = g_bytes_new(state.pixels().as_ptr(), 4096);
                let image = gdk_pixbuf_new_from_bytes(bytes, 0, 1, 8, 32, 32, 128);
                gtk_status_icon_set_from_pixbuf(self.icon, image);
                gtk_status_icon_set_tooltip_text(self.icon, title.as_ptr());
                g_object_unref(image);
                g_bytes_unref(bytes);
            }
            let symbol = if paused { "Ⅱ" } else { "▶" };
            let mode = if state.auto { "✳" } else { "−" };
            let text = CString::new(format!(
                "<big><b>{}</b></big>  {symbol} {mode}",
                state.glyph()
            ))
            .unwrap();
            gtk_label_set_markup(self.label, text.as_ptr());
            let help = if state.pinned {
                "Индикатор закреплён"
            } else {
                "Правая кнопка — переместить"
            };
            let tip =
                CString::new(format!("{}\nЩелчок — сменить язык\n{help}", state.title())).unwrap();
            gtk_widget_set_tooltip_text(self.window, tip.as_ptr());
            if let Some(item) = &self.sni {
                item.changed();
            }
        }
    }
}
impl Drop for Tray {
    fn drop(&mut self) {
        self.sni.take();
        unsafe {
            if !self.icon.is_null() {
                gtk_status_icon_set_visible(self.icon, 0);
                g_object_unref(self.icon);
            }
            gtk_widget_destroy(self.menu);
            g_object_unref(self.menu);
            gtk_widget_destroy(self.window);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn english_flag_matches_layout_variant() {
        let us = State {
            layout: "EN",
            flags: true,
            ..State::default()
        };
        let gb = State {
            british: true,
            ..us
        };
        assert_eq!((us.glyph(), gb.glyph()), ("🇺🇸", "🇬🇧"));
        assert_ne!(us.pixels(), gb.pixels());
    }

    #[test]
    fn icons_encode_both_switches_without_color() {
        let mut set = std::collections::HashSet::new();
        for layout in ["RU", "EN"] {
            for flags in [false, true] {
                for paused in [false, true] {
                    for auto in [false, true] {
                        let s = State {
                            layout,
                            flags,
                            paused,
                            auto,
                            ..State::default()
                        };
                        let mask = s
                            .pixels()
                            .as_chunks::<4>()
                            .0
                            .iter()
                            .map(|p| p[0] > 50)
                            .collect::<Vec<_>>();
                        assert!(set.insert(mask));
                        assert_eq!(s.menu()[6].0, if paused { "resume" } else { "pause" });
                    }
                }
            }
        }
    }
}
