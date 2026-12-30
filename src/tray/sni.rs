//! Small StatusNotifierItem + DBusMenu service on the default GIO main context.
//! Both endpoints read the same state and enqueue the same commands as GTK.
use super::*;
use std::ffi::CStr;
use std::ptr::null;

const ITEM: &CStr = c"/StatusNotifierItem";
const MENU: &CStr = c"/Menu";
const IFACE: &CStr = c"org.kde.StatusNotifierItem";
const DBUS_MENU: &CStr = c"com.canonical.dbusmenu";
const WATCHER: &CStr = c"org.kde.StatusNotifierWatcher";

const XML:&CStr=c"<node>
<interface name='org.kde.StatusNotifierItem'>
 <property name='Category' type='s' access='read'/>
 <property name='Id' type='s' access='read'/>
 <property name='Title' type='s' access='read'/>
 <property name='Status' type='s' access='read'/>
 <property name='WindowId' type='u' access='read'/>
 <property name='IconName' type='s' access='read'/>
 <property name='IconPixmap' type='a(iiay)' access='read'/>
 <property name='ToolTip' type='(sa(iiay)ss)' access='read'/>
 <property name='ItemIsMenu' type='b' access='read'/>
 <property name='Menu' type='o' access='read'/>
 <method name='Activate'><arg type='i'/><arg type='i'/></method>
 <method name='SecondaryActivate'><arg type='i'/><arg type='i'/></method>
 <method name='ContextMenu'><arg type='i'/><arg type='i'/></method>
 <method name='Scroll'><arg type='i'/><arg type='s'/></method>
 <signal name='NewIcon'/><signal name='NewToolTip'/><signal name='NewTitle'/>
</interface>
<interface name='com.canonical.dbusmenu'>
 <property name='Version' type='u' access='read'/>
 <property name='TextDirection' type='s' access='read'/>
 <property name='Status' type='s' access='read'/>
 <property name='IconThemePath' type='as' access='read'/>
 <method name='GetLayout'><arg type='i'/><arg type='i'/><arg type='as'/><arg direction='out' type='u'/><arg direction='out' type='(ia{sv}av)'/></method>
 <method name='GetGroupProperties'><arg type='ai'/><arg type='as'/><arg direction='out' type='a(ia{sv})'/></method>
 <method name='GetProperty'><arg type='i'/><arg type='s'/><arg direction='out' type='v'/></method>
 <method name='Event'><arg type='i'/><arg type='s'/><arg type='v'/><arg type='u'/></method>
 <method name='EventGroup'><arg type='a(isvu)'/><arg direction='out' type='ai'/></method>
 <method name='AboutToShow'><arg type='i'/><arg direction='out' type='b'/></method>
 <method name='AboutToShowGroup'><arg type='ai'/><arg direction='out' type='ai'/><arg direction='out' type='ai'/></method>
 <signal name='LayoutUpdated'><arg type='u'/><arg type='i'/></signal>
</interface></node>";

#[repr(C)]
struct Vtable {
    method: unsafe extern "C" fn(Ptr, Str, Str, Str, Str, Ptr, Ptr, Ptr),
    property: unsafe extern "C" fn(Ptr, Str, Str, Str, Str, Ptr, Ptr) -> Ptr,
    setter: usize,
    padding: [usize; 8],
}
static VTABLE: Vtable = Vtable {
    method,
    property,
    setter: 0,
    padding: [0; 8],
};
#[link(name = "libgio-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_bus_get_sync(kind: i32, cancel: Ptr, error: Ptr) -> Ptr;
    fn g_bus_watch_name_on_connection(
        bus: Ptr,
        name: Str,
        flags: i32,
        appeared: unsafe extern "C" fn(Ptr, Str, Str, Ptr),
        vanished: unsafe extern "C" fn(Ptr, Str, Ptr),
        data: Ptr,
        destroy: unsafe extern "C" fn(Ptr),
    ) -> u32;
    fn g_bus_unwatch_name(id: u32);
    fn g_dbus_node_info_new_for_xml(xml: Str, error: Ptr) -> Ptr;
    fn g_dbus_node_info_lookup_interface(node: Ptr, name: Str) -> Ptr;
    fn g_dbus_node_info_unref(node: Ptr);
    fn g_dbus_connection_register_object(
        bus: Ptr,
        path: Str,
        info: Ptr,
        table: *const Vtable,
        data: Ptr,
        destroy: unsafe extern "C" fn(Ptr),
        error: Ptr,
    ) -> u32;
    fn g_dbus_connection_unregister_object(bus: Ptr, id: u32) -> i32;
    fn g_dbus_connection_flush_sync(bus: Ptr, cancel: Ptr, error: Ptr) -> i32;
    fn g_dbus_connection_emit_signal(
        bus: Ptr,
        to: Str,
        path: Str,
        interface: Str,
        signal: Str,
        args: Ptr,
        error: Ptr,
    ) -> i32;
    fn g_dbus_connection_call(
        bus: Ptr,
        to: Str,
        path: Str,
        interface: Str,
        method: Str,
        params: Ptr,
        reply: Str,
        flags: i32,
        timeout: i32,
        cancel: Ptr,
        callback: unsafe extern "C" fn(Ptr, Ptr, Ptr),
        data: Ptr,
    );
    fn g_dbus_connection_call_finish(bus: Ptr, result: Ptr, error: Ptr) -> Ptr;
    fn g_dbus_method_invocation_return_value(inv: Ptr, result: Ptr);
}
#[link(name = "libglib-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_variant_parse(kind: Str, text: Str, limit: Str, end: Ptr, error: Ptr) -> Ptr;
    fn g_variant_get_child_value(value: Ptr, index: usize) -> Ptr;
    fn g_variant_n_children(value: Ptr) -> usize;
    fn g_variant_get_int32(value: Ptr) -> i32;
    fn g_variant_get_string(value: Ptr, len: Ptr) -> Str;
    fn g_variant_new_from_bytes(kind: Str, bytes: Ptr, trusted: i32) -> Ptr;
    fn g_variant_new(format: Str, ...) -> Ptr;
    fn g_variant_new_array(kind: Str, children: *const Ptr, count: usize) -> Ptr;
    fn g_variant_unref(value: Ptr);
    fn g_variant_take_ref(value: Ptr) -> Ptr;
}

// Only fixed strings and enums from State enter GVariant source text.
// g_variant_parse returns a non-floating reference.
fn variant(text: &str) -> Ptr {
    let source = CString::new(text).unwrap();
    unsafe { g_variant_parse(null(), source.as_ptr(), null(), null_mut(), null_mut()) }
}
// The returned floating reference is consumed by the enclosing GVariant.
unsafe fn image_bytes(pixels: &[u8]) -> Ptr {
    unsafe {
        let bytes = g_bytes_new(pixels.as_ptr(), pixels.len());
        let data = g_variant_new_from_bytes(c"ay".as_ptr(), bytes, 1);
        g_bytes_unref(bytes);
        data
    }
}
unsafe fn icon(state: State) -> Ptr {
    unsafe {
        let sizes = icon::SIZES.map(|size| {
            let mut pixels = state.pixels(size);
            for px in pixels.as_chunks_mut::<4>().0 {
                px.rotate_right(1); // SNI expects network-order ARGB.
            }
            let n = size as i32;
            g_variant_new(c"(ii@ay)".as_ptr(), n, n, image_bytes(&pixels))
        });
        g_variant_take_ref(g_variant_new_array(null(), sizes.as_ptr(), sizes.len()))
    }
}
unsafe extern "C" fn property(
    _: Ptr,
    _: Str,
    _: Str,
    iface: Str,
    name: Str,
    _: Ptr,
    data: Ptr,
) -> Ptr {
    let state = unsafe { &*data.cast::<Shared>() }.state.get();
    let menu = unsafe { CStr::from_ptr(iface) } == DBUS_MENU;
    match unsafe { CStr::from_ptr(name) }.to_bytes() {
        b"Category" => variant("'Hardware'"),
        b"Id" => variant("'layout-switcher'"),
        b"Title" => variant(&format!("'{}'", state.title())),
        b"Status" => variant(if menu { "'normal'" } else { "'Active'" }),
        b"IconName" => variant("''"),
        b"WindowId" => variant("uint32 0"),
        b"IconPixmap" => unsafe { icon(state) },
        b"ToolTip" => variant(&format!(
            "('layout-switcher', @a(iiay) [], 'Layout Switcher', '{}')",
            state.title()
        )),
        b"ItemIsMenu" => variant("false"),
        b"Menu" => variant("objectpath '/Menu'"),
        b"Version" => variant("uint32 4"),
        b"TextDirection" => variant("'ltr'"),
        b"IconThemePath" => variant("@as []"),
        _ => null_mut(),
    }
}
unsafe fn child<T>(value: Ptr, n: usize, read: impl FnOnce(Ptr) -> T) -> T {
    unsafe {
        let part = g_variant_get_child_value(value, n);
        let result = read(part);
        g_variant_unref(part);
        result
    }
}
unsafe fn menu_call(shared: &Shared, method: &[u8], args: Ptr) -> Ptr {
    let menu = shared.state.get().menu();
    let item = |args| unsafe { child(args, 0, |p| g_variant_get_int32(p)) };
    let text = |args| unsafe {
        child(args, 1, |p| {
            CStr::from_ptr(g_variant_get_string(p, null_mut()))
                .to_bytes()
                .to_vec()
        })
    };
    let lookup = |id: i32| {
        usize::try_from(id)
            .ok()
            .and_then(|i| i.checked_sub(1))
            .and_then(|i| menu.get(i))
    };
    let event = |args| {
        if let Some((cmd, _)) = lookup(item(args))
            && text(args) == b"clicked"
        {
            shared.push(cmd);
        }
    };
    let attributes =
        |label: &str| format!("{{'label': <'{label}'>, 'visible': <true>, 'enabled': <true>}}");
    match method {
        b"GetLayout" => {
            let id = item(args);
            let revision = shared.revision.get();
            let entry = if let Some((_, label)) = lookup(id) {
                format!("({id}, {}, @av [])", attributes(label))
            } else {
                let children = menu
                    .iter()
                    .enumerate()
                    .map(|(i, (_, label))| format!("<({}, {}, @av [])>", i + 1, attributes(label)))
                    .collect::<Vec<_>>()
                    .join(",");
                format!("(0, {{'children-display': <'submenu'>}}, [{children}])")
            };
            variant(&format!("(uint32 {revision}, {entry})"))
        }
        b"GetGroupProperties" => {
            let rows = menu
                .iter()
                .enumerate()
                .map(|(i, (_, label))| format!("({}, {})", i + 1, attributes(label)))
                .collect::<Vec<_>>()
                .join(",");
            variant(&format!("([{rows}],)"))
        }
        b"GetProperty" => match text(args).as_slice() {
            b"label" => variant(&format!(
                "(<'{}'>,)",
                lookup(item(args)).map_or("", |(_, s)| s)
            )),
            b"visible" | b"enabled" => variant("(<true>,)"),
            _ => variant("(<''>,)"),
        },
        b"Event" => {
            event(args);
            null_mut()
        }
        b"EventGroup" => unsafe {
            child(args, 0, |group| {
                for n in 0..g_variant_n_children(group) {
                    child(group, n, event);
                }
            });
            variant("(@ai [],)")
        },
        b"AboutToShow" => variant("(false,)"),
        b"AboutToShowGroup" => variant("(@ai [], @ai [])"),
        _ => null_mut(),
    }
}

unsafe extern "C" fn method(
    _: Ptr,
    _: Str,
    _: Str,
    iface: Str,
    name: Str,
    args: Ptr,
    inv: Ptr,
    data: Ptr,
) {
    unsafe {
        let shared = &*data.cast::<Shared>();
        let m = CStr::from_ptr(name).to_bytes();
        let reply = if CStr::from_ptr(iface) == DBUS_MENU {
            menu_call(shared, m, args)
        } else {
            match m {
                b"Activate" => shared.push("show"),
                b"SecondaryActivate" => shared.push("toggle-layout"),
                b"ContextMenu" => shared.push("settings"),
                _ => {}
            }
            null_mut()
        };
        g_dbus_method_invocation_return_value(inv, reply);
        if !reply.is_null() {
            g_variant_unref(reply);
        }
    }
}

unsafe extern "C" fn release(data: Ptr) {
    unsafe { drop(Rc::from_raw(data.cast::<Shared>())) }
}
unsafe extern "C" fn registered(bus: Ptr, result: Ptr, data: Ptr) {
    unsafe {
        let (shared, generation) = *Box::from_raw(data.cast::<(Rc<Shared>, u64)>());
        let reply = g_dbus_connection_call_finish(bus, result, null_mut());
        if shared.generation.get() == generation {
            shared.registered.set(!reply.is_null());
        }
        if !reply.is_null() {
            g_variant_unref(reply);
        }
    }
}
unsafe extern "C" fn appeared(bus: Ptr, _: Str, owner: Str, data: Ptr) {
    unsafe {
        Rc::increment_strong_count(data.cast::<Shared>());
        let shared = Rc::from_raw(data.cast::<Shared>());
        let generation = shared.generation.get();
        let context = Box::into_raw(Box::new((shared, generation)));
        let arg = variant("('/StatusNotifierItem',)");
        g_dbus_connection_call(
            bus,
            owner,
            c"/StatusNotifierWatcher".as_ptr(),
            WATCHER.as_ptr(),
            c"RegisterStatusNotifierItem".as_ptr(),
            arg,
            null(),
            0,
            2000,
            null_mut(),
            registered,
            context.cast(),
        );
        g_variant_unref(arg);
    }
}
unsafe extern "C" fn vanished(_: Ptr, _: Str, data: Ptr) {
    let shared = unsafe { &*data.cast::<Shared>() };
    shared
        .generation
        .set(shared.generation.get().wrapping_add(1));
    shared.registered.set(false);
}

fn notification(event: Notice) -> Ptr {
    let message = match event {
        Notice::Corrected => "Раскладка исправлена",
        Notice::Paused => "Проверка ввода приостановлена",
        Notice::Resumed => "Проверка ввода возобновлена",
        Notice::BadProfile => "Не удалось прочитать профиль. Сохранены последние рабочие значения.",
    };
    let message = CString::new(message).unwrap();
    // The notification service's image-data hint uses straight RGBA (not
    // SNI's ARGB). Keep the app-icon name for hosts that ignore this hint.
    unsafe {
        let pixels = crate::brand::rgba(48);
        let image = g_variant_new(
            c"(iiibii@ay)".as_ptr(),
            48,
            48,
            192,
            1,
            8,
            4,
            image_bytes(&pixels),
        );
        let hint = g_variant_new(c"{sv}".as_ptr(), c"image-data".as_ptr(), image);
        let hints = g_variant_new_array(null(), &hint, 1);
        let actions = g_variant_new_array(c"s".as_ptr(), null(), 0);
        let title = c"Layout Switcher".as_ptr();
        g_variant_take_ref(g_variant_new(
            c"(susss@as@a{sv}i)".as_ptr(),
            title,
            0u32,
            c"layout-switcher".as_ptr(),
            title,
            message.as_ptr(),
            actions,
            hints,
            2500,
        ))
    }
}

unsafe extern "C" fn notified(bus: Ptr, result: Ptr, _: Ptr) {
    unsafe {
        let reply = g_dbus_connection_call_finish(bus, result, null_mut());
        if reply.is_null() {
            eprintln!("Сервис уведомлений недоступен");
        } else {
            g_variant_unref(reply);
        }
    }
}

pub(super) struct Item {
    bus: Ptr,
    objects: Vec<u32>,
    watch: u32,
    shared: Rc<Shared>,
}
impl Item {
    pub(super) fn new(shared: &Rc<Shared>) -> Option<Self> {
        unsafe {
            let bus = g_bus_get_sync(2, null_mut(), null_mut());
            if bus.is_null() {
                return None;
            }
            let mut item = Self {
                bus,
                objects: vec![],
                watch: 0,
                shared: shared.clone(),
            };
            let node = g_dbus_node_info_new_for_xml(XML.as_ptr(), null_mut());
            if node.is_null() {
                return None;
            }
            // GIO owns a strong reference for each callback registration.
            let user_data = || Rc::into_raw(shared.clone()).cast_mut().cast();
            for (path, iface) in [(ITEM, IFACE), (MENU, DBUS_MENU)] {
                let info = g_dbus_node_info_lookup_interface(node, iface.as_ptr());
                let data = user_data();
                let id = g_dbus_connection_register_object(
                    bus,
                    path.as_ptr(),
                    info,
                    &VTABLE,
                    data,
                    release,
                    null_mut(),
                );
                if id == 0 {
                    release(data);
                    g_dbus_node_info_unref(node);
                    return None;
                }
                item.objects.push(id);
            }
            g_dbus_node_info_unref(node);
            item.watch = g_bus_watch_name_on_connection(
                bus,
                WATCHER.as_ptr(),
                0,
                appeared,
                vanished,
                user_data(),
                release,
            );
            Some(item)
        }
    }
    pub(super) fn notify(&self, event: Notice) {
        let args = notification(event);
        let service = c"org.freedesktop.Notifications".as_ptr();
        unsafe {
            g_dbus_connection_call(
                self.bus,
                service,
                c"/org/freedesktop/Notifications".as_ptr(),
                service,
                c"Notify".as_ptr(),
                args,
                c"(u)".as_ptr(),
                0,
                2000,
                null_mut(),
                notified,
                null_mut(),
            );
            g_variant_unref(args);
        }
    }

    pub(super) fn changed(&self) {
        let rev = self.shared.revision.get().wrapping_add(1);
        self.shared.revision.set(rev);
        if !self.shared.registered.get() {
            return;
        }
        unsafe {
            for signal in [c"NewTitle", c"NewIcon", c"NewToolTip"] {
                g_dbus_connection_emit_signal(
                    self.bus,
                    null(),
                    ITEM.as_ptr(),
                    IFACE.as_ptr(),
                    signal.as_ptr(),
                    null_mut(),
                    null_mut(),
                );
            }
            let arg = variant(&format!("(uint32 {rev}, 0)"));
            g_dbus_connection_emit_signal(
                self.bus,
                null(),
                MENU.as_ptr(),
                DBUS_MENU.as_ptr(),
                c"LayoutUpdated".as_ptr(),
                arg,
                null_mut(),
            );
            g_variant_unref(arg);
        }
    }
}
impl Drop for Item {
    fn drop(&mut self) {
        unsafe {
            if self.watch != 0 {
                g_bus_unwatch_name(self.watch);
            }
            for id in &self.objects {
                g_dbus_connection_unregister_object(self.bus, *id);
            }
            // The final menu command may itself be “Exit”. Deliver its D-Bus
            // reply before the process terminates, even on a fast shutdown.
            if self.shared.registered.get() {
                g_dbus_connection_flush_sync(self.bus, null_mut(), null_mut());
            }
            g_object_unref(self.bus);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[link(name = "libglib-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
    unsafe extern "C" {
        fn g_variant_get_type_string(v: Ptr) -> Str;
    }
    fn check(result: Ptr, kind: &str) {
        assert!(!result.is_null());
        unsafe {
            assert_eq!(
                CStr::from_ptr(g_variant_get_type_string(result)).to_bytes(),
                kind.as_bytes()
            );
            g_variant_unref(result);
        }
    }

    #[test]
    fn notification_signatures() {
        for event in [
            Notice::Corrected,
            Notice::Paused,
            Notice::Resumed,
            Notice::BadProfile,
        ] {
            check(notification(event), "(susssasa{sv}i)");
        }
    }

    #[test]
    fn signatures_and_commands_without_bus() {
        let shared = Shared::default();
        unsafe {
            let node = g_dbus_node_info_new_for_xml(XML.as_ptr(), null_mut());
            assert!(!node.is_null());
            for interface in [IFACE, DBUS_MENU] {
                assert!(!g_dbus_node_info_lookup_interface(node, interface.as_ptr()).is_null());
            }
            g_dbus_node_info_unref(node);
            check(icon(shared.state.get()), "a(iiay)");
            for (method, arg, expected) in [
                ("GetLayout", "(0,-1,@as [])", "(u(ia{sv}av))"),
                ("GetLayout", "(2,0,@as [])", "(u(ia{sv}av))"),
                ("GetGroupProperties", "(@ai [],@as [])", "(a(ia{sv}))"),
                ("GetProperty", "(1,'label')", "(v)"),
                ("AboutToShow", "(0,)", "(b)"),
                ("AboutToShowGroup", "(@ai [],)", "(aiai)"),
                (
                    "EventGroup",
                    "([(1,'clicked',<0>,uint32 0),(7,'clicked',<0>,uint32 0),(-1,'clicked',<0>,uint32 0)],)",
                    "(ai)",
                ),
            ] {
                let args = variant(arg);
                assert!(!args.is_null());
                check(menu_call(&shared, method.as_bytes(), args), expected);
                g_variant_unref(args);
            }
            assert_eq!(
                shared.queue.take().into_iter().collect::<Vec<_>>(),
                ["show", "pause"]
            );
        }
    }
}
