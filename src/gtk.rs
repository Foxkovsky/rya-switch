//! Small GTK 3 bindings for the resident window. All handles are used on the GTK
//! thread. Containers own their children, and the window is hidden on close.
#![allow(unsafe_op_in_unsafe_fn)]
use std::{
    cell::{Cell, RefCell},
    ffi::{CStr, CString, c_char, c_void},
    ptr,
};
pub type P = *mut c_void;
pub fn c(s: &str) -> CString {
    CString::new(s).unwrap_or_default()
}
pub unsafe fn text(raw: *const c_char) -> String {
    if raw.is_null() {
        String::new()
    } else {
        CStr::from_ptr(raw).to_string_lossy().into_owned()
    }
}
#[link(name = "libgtk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    pub fn gtk_events_pending() -> i32;
    pub fn gtk_main_iteration_do(blocking: i32) -> i32;
    pub fn gtk_init_check(argc: P, argv: P) -> i32;
    pub fn gtk_main();
    pub fn gtk_main_quit();
    pub fn gtk_window_new(ty: i32) -> P;
    fn gtk_window_is_active(w: P) -> i32;
    fn gtk_window_has_toplevel_focus(w: P) -> i32;
    fn gtk_widget_get_toplevel(w: P) -> P;
    pub fn gtk_window_present(w: P);
    pub fn gtk_window_present_with_time(w: P, time: u32);
    pub fn gtk_widget_add_events(w: P, mask: i32);
    pub fn gtk_widget_get_window(w: P) -> P;
    pub fn gtk_widget_realize(w: P);
    pub fn gtk_window_set_title(w: P, t: *const c_char);
    pub fn gtk_window_set_default_size(w: P, x: i32, y: i32);
    pub fn gtk_window_set_icon_name(w: P, t: *const c_char);
    pub fn gtk_window_set_position(w: P, p: i32);
    pub fn gtk_widget_show_all(w: P);
    pub fn gtk_widget_hide(w: P);
    pub fn gtk_widget_grab_focus(w: P);
    pub fn gtk_widget_get_visible(w: P) -> i32;
    pub fn gtk_widget_has_focus(w: P) -> i32;
    pub fn gtk_widget_set_tooltip_text(w: P, t: *const c_char);
    pub fn gtk_widget_set_sensitive(w: P, s: i32);
    pub fn gtk_widget_set_valign(w: P, a: i32);
    pub fn gtk_widget_get_accessible(w: P) -> P;
    pub fn gtk_box_reorder_child(b: P, child: P, position: i32);
    pub fn gtk_size_group_new(mode: i32) -> P;
    pub fn gtk_size_group_add_widget(group: P, w: P);
    pub fn gtk_container_add(parent: P, child: P);
    pub fn gtk_container_set_border_width(w: P, n: u32);
    pub fn gtk_box_new(orient: i32, gap: i32) -> P;
    pub fn gtk_box_pack_start(b: P, w: P, expand: i32, fill: i32, pad: u32);
    pub fn gtk_label_new(s: *const c_char) -> P;
    pub fn gtk_label_set_text(w: P, s: *const c_char);
    pub fn gtk_label_set_xalign(w: P, x: f32);
    pub fn gtk_label_set_line_wrap(w: P, y: i32);
    pub fn gtk_label_set_max_width_chars(w: P, n: i32);
    pub fn gtk_label_set_ellipsize(w: P, mode: i32);
    pub fn gtk_entry_new() -> P;
    pub fn gtk_entry_set_placeholder_text(w: P, t: *const c_char);
    pub fn gtk_entry_set_width_chars(w: P, n: i32);
    pub fn gtk_entry_set_text(w: P, t: *const c_char);
    pub fn gtk_entry_get_text(w: P) -> *const c_char;
    pub fn gtk_entry_grab_focus_without_selecting(w: P);
    pub fn gtk_button_new_with_label(s: *const c_char) -> P;
    pub fn gtk_button_set_label(w: P, s: *const c_char);
    pub fn gtk_button_new() -> P;
    pub fn gtk_editable_set_position(w: P, p: i32);
    pub fn gtk_widget_get_mapped(w: P) -> i32;
    pub fn gtk_image_new_from_icon_name(s: *const c_char, size: i32) -> P;
    pub fn gtk_button_new_from_icon_name(s: *const c_char, size: i32) -> P;
    pub fn gtk_switch_new() -> P;
    pub fn gtk_switch_get_active(w: P) -> i32;
    pub fn gtk_switch_set_active(w: P, active: i32);
    pub fn gtk_combo_box_text_new() -> P;
    pub fn gtk_combo_box_text_append(w: P, id: *const c_char, s: *const c_char);
    pub fn gtk_combo_box_text_remove_all(w: P);
    pub fn gtk_combo_box_set_active_id(w: P, id: *const c_char) -> i32;
    pub fn gtk_combo_box_get_active_id(w: P) -> *const c_char;
    pub fn gtk_stack_new() -> P;
    pub fn gtk_stack_set_homogeneous(w: P, x: i32);
    pub fn gtk_stack_add_named(w: P, child: P, s: *const c_char);
    pub fn gtk_stack_set_visible_child_name(w: P, s: *const c_char);
    pub fn gtk_scrolled_window_new(h: P, v: P) -> P;
    fn gtk_style_context_add_class(w: P, s: *const c_char);
    fn gtk_style_context_remove_class(w: P, s: *const c_char);
    fn gtk_widget_get_style_context(w: P) -> P;
    fn gtk_css_provider_new() -> P;
    fn gtk_css_provider_load_from_data(
        provider: P,
        data: *const c_char,
        len: isize,
        error: P,
    ) -> i32;
    fn gtk_style_context_add_provider_for_screen(screen: P, provider: P, priority: u32);
}
#[link(name = "libgobject-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    pub fn g_signal_connect_data(
        w: P,
        name: *const c_char,
        callback: *const (),
        data: P,
        free: *const (),
        flags: u32,
    ) -> u64;
    pub fn g_type_check_instance_is_a(w: P, ty: usize) -> i32;
    pub fn g_object_unref(o: P);
    fn g_object_set(o: P, first: *const c_char, ...);
}
#[link(name = "libglib-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    pub fn g_unix_fd_add(
        fd: i32,
        condition: i32,
        callback: unsafe extern "C" fn(i32, i32, P) -> i32,
        data: P,
    ) -> u32;
    pub fn g_timeout_add(ms: u32, callback: unsafe extern "C" fn(P) -> i32, data: P) -> u32;
    pub fn g_free(p: P);
}
#[link(name = "libgdk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gdk_screen_get_default() -> P;
    pub fn gdk_window_get_events(w: P) -> i32;
    pub fn gdk_x11_get_server_time(w: P) -> u32;
    pub fn gdk_display_get_default() -> P;
    pub fn gdk_x11_display_get_type() -> usize;
    pub fn gdk_x11_display_get_xdisplay(d: P) -> P;
    pub fn gdk_keymap_get_for_display(d: P) -> P;
    pub fn gdk_keymap_get_entries_for_keyval(k: P, v: u32, out: *mut *mut i32, n: *mut i32) -> i32;
}
pub unsafe fn accessible_name(widget: P, name: &str) {
    let object = gtk_widget_get_accessible(widget);
    if !object.is_null() {
        g_object_set(
            object,
            c"accessible-name".as_ptr(),
            c(name).as_ptr(),
            ptr::null::<c_char>(),
        );
    }
}
pub unsafe fn css(s: &str) {
    let provider = gtk_css_provider_new();
    gtk_css_provider_load_from_data(
        provider,
        s.as_ptr().cast(),
        s.len() as isize,
        ptr::null_mut(),
    );
    gtk_style_context_add_provider_for_screen(gdk_screen_get_default(), provider, 600);
    g_object_unref(provider);
}
pub unsafe fn mark(w: P, s: &str, yes: bool) {
    let ctx = gtk_widget_get_style_context(w);
    if yes {
        gtk_style_context_add_class(ctx, c(s).as_ptr())
    } else {
        gtk_style_context_remove_class(ctx, c(s).as_ptr())
    }
}
pub unsafe fn pack(parent: P, child: P, expand: bool) -> P {
    gtk_box_pack_start(parent, child, expand.into(), 1, 0);
    child
}
pub unsafe fn row(parent: P, spacing: i32) -> P {
    pack(parent, gtk_box_new(0, spacing), false)
}
pub unsafe fn label(parent: P, s: &str, class: &str, grow: bool) -> P {
    let l = gtk_label_new(c(s).as_ptr());
    gtk_label_set_xalign(l, 0.0);
    if !class.is_empty() {
        mark(l, class, true);
    }
    pack(parent, l, grow)
}
pub unsafe fn hint(parent: P, s: &str) -> P {
    let l = label(parent, s, "hint", false);
    gtk_label_set_line_wrap(l, 1);
    gtk_label_set_max_width_chars(l, 46);
    l
}
pub unsafe fn set(l: P, s: &str) {
    gtk_label_set_text(l, c(s).as_ptr())
}
pub unsafe fn add_choice(w: P, key: &str, name: &str) {
    gtk_combo_box_text_append(w, c(key).as_ptr(), c(name).as_ptr());
}
pub unsafe fn select(w: P, key: &str) {
    gtk_combo_box_set_active_id(w, c(key).as_ptr());
}
pub unsafe fn selected(w: P) -> String {
    text(gtk_combo_box_get_active_id(w))
}
pub unsafe fn entry(parent: P, placeholder: &str) -> P {
    let e = gtk_entry_new();
    gtk_entry_set_width_chars(e, 9);
    gtk_entry_set_placeholder_text(e, c(placeholder).as_ptr());
    gtk_widget_set_tooltip_text(e, c(placeholder).as_ptr());
    pack(parent, e, true)
}
pub unsafe fn read(w: P) -> String {
    text(gtk_entry_get_text(w))
}
pub unsafe fn write(w: P, s: &str) {
    if read(w) != s {
        gtk_entry_set_text(w, c(s).as_ptr())
    }
}
pub unsafe fn button(parent: P, s: &str, command: &str) -> P {
    let b = gtk_button_new_with_label(c(s).as_ptr());
    on(b, "clicked", command);
    pack(parent, b, false)
}
pub unsafe fn icon(parent: P, name: &str, title: &str, command: &str) -> P {
    let b = gtk_button_new_from_icon_name(c(name).as_ptr(), 1);
    gtk_widget_set_tooltip_text(b, c(title).as_ptr());
    on(b, "clicked", command);
    pack(parent, b, false)
}
thread_local! {
    static EVENTS: RefCell<Vec<String>>=const{RefCell::new(Vec::new())};
    static REFRESH: Cell<bool>=const{Cell::new(false)};
}
pub fn quiet(f: impl FnOnce()) {
    let prev = REFRESH.replace(true);
    f();
    REFRESH.set(prev);
}
pub fn take() -> Vec<String> {
    EVENTS.take()
}
pub fn enqueue_draft(link: &str) {
    EVENTS.with_borrow_mut(|q| q.push(format!("draft/{link}")));
}
unsafe extern "C" fn released(data: P, _closure: P) {
    drop(Box::from_raw(data.cast::<String>()))
}
unsafe extern "C" fn enqueue(_w: P, data: P) {
    if !REFRESH.get() {
        EVENTS.with_borrow_mut(|q| q.push((*data.cast::<String>()).clone()));
    }
}
unsafe extern "C" fn notify(w: P, _spec: P, data: P) {
    enqueue(w, data)
}
unsafe extern "C" fn hide(w: P, _event: P, _data: P) -> i32 {
    gtk_widget_hide(w);
    1
}
pub unsafe fn on(w: P, signal: &str, command: &str) {
    let handler = if signal.starts_with("notify::") {
        notify as *const ()
    } else {
        enqueue as *const ()
    };
    let cmd = Box::into_raw(Box::new(command.to_owned()));
    g_signal_connect_data(
        w,
        c(signal).as_ptr(),
        handler,
        cmd.cast(),
        released as *const (),
        0,
    );
}
pub unsafe fn close_to_tray(w: P) {
    g_signal_connect_data(
        w,
        c"delete-event".as_ptr(),
        hide as *const (),
        ptr::null_mut(),
        ptr::null(),
        0,
    );
}

// Bind confirmation to the exact visible data, even if an IPC message opens a
// new search between the GTK click and the next iteration of the control loop.
pub fn confirmed_command(q: &str, site: &str, engine: &str) -> String {
    format!("submit/{}", serde_json::json!([q, site, engine]))
}
pub unsafe fn search_focused(query: P) -> bool {
    let window = gtk_widget_get_toplevel(query);
    gtk_widget_get_mapped(query) != 0
        && gtk_window_is_active(window) != 0
        && gtk_window_has_toplevel_focus(window) != 0
}
pub unsafe fn on_submit(button: P, fields: [P; 3]) {
    unsafe extern "C" fn clicked(_: P, data: P) {
        let [query, site, engine] = *data.cast::<[P; 3]>();
        if !search_focused(query) {
            return;
        }
        let cmd = confirmed_command(&read(query), &read(site), &selected(engine));
        EVENTS.with_borrow_mut(|q| q.push(cmd));
    }
    unsafe extern "C" fn release(data: P, _: P) {
        drop(Box::from_raw(data.cast::<[P; 3]>()))
    }
    g_signal_connect_data(
        button,
        c"clicked".as_ptr(),
        clicked as *const (),
        Box::into_raw(Box::new(fields)).cast(),
        release as *const (),
        0,
    );
}
