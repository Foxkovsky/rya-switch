//! Read Cinnamon's current assignments only while saving new shortcuts.
//! Loading, deleting or repairing an existing profile must always remain possible.
use super::parse_accelerator;
use crate::gtk::{P, g_object_unref};
use std::collections::{BTreeMap, BTreeSet};
use std::ffi::{CStr, CString, c_char};
use std::ptr::{null, null_mut};

type Str = *const c_char;
type Strings = *mut *mut c_char;

#[link(name = "libgio-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_settings_schema_source_get_default() -> P;
    fn g_settings_schema_source_lookup(source: P, name: Str, recursive: i32) -> P;
    fn g_settings_schema_get_path(schema: P) -> Str;
    fn g_settings_schema_list_keys(schema: P) -> Strings;
    fn g_settings_schema_unref(schema: P);
    fn g_settings_new_full(schema: P, backend: P, path: Str) -> P;
    fn g_settings_get_value(settings: P, name: Str) -> P;
}
#[link(name = "libglib-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_variant_is_of_type(value: P, ty: Str) -> i32;
    fn g_variant_dup_strv(value: P, length: *mut usize) -> Strings;
    fn g_variant_unref(value: P);
    fn g_strfreev(values: Strings);
}

// SAFETY: consume one GLib-owned, null-terminated strv returned with full ownership.
unsafe fn strings(values: Strings) -> Vec<String> {
    let mut result = Vec::new();
    if !values.is_null() {
        unsafe {
            let mut item = values;
            while !(*item).is_null() {
                result.push(CStr::from_ptr(*item).to_string_lossy().into_owned());
                item = item.add(1);
            }
            g_strfreev(values);
        }
    }
    result
}

fn bindings(name: &CStr, path: Option<&CStr>) -> Vec<(String, Vec<String>)> {
    let mut result = Vec::new();
    // GSettings aborts on unknown schemas or invalid paths. Look up optional
    // schemas first and read only string arrays, never a custom command or name.
    unsafe {
        let source = g_settings_schema_source_get_default();
        if source.is_null() {
            return result;
        }
        let schema = g_settings_schema_source_lookup(source, name.as_ptr(), 1);
        if schema.is_null() {
            return result;
        }
        if g_settings_schema_get_path(schema).is_null() != path.is_some() {
            g_settings_schema_unref(schema);
            return result;
        }
        let keys = strings(g_settings_schema_list_keys(schema));
        let settings = g_settings_new_full(schema, null_mut(), path.map_or(null(), CStr::as_ptr));
        g_settings_schema_unref(schema);
        for key in keys {
            if path.is_some() && key != "binding" {
                continue;
            }
            let name = CString::new(key.as_str()).expect("GSettings key is a C string");
            let value = g_settings_get_value(settings, name.as_ptr());
            if g_variant_is_of_type(value, c"as".as_ptr()) != 0 {
                result.push((key, strings(g_variant_dup_strv(value, null_mut()))));
            }
            g_variant_unref(value);
        }
        g_object_unref(settings);
    }
    result
}

fn custom(id: &str) -> Vec<String> {
    if id.is_empty() || id == "__dummy__" || id.contains('/') {
        return Vec::new();
    }
    let path = CString::new(format!(
        "/org/cinnamon/desktop/keybindings/custom-keybindings/{id}/"
    ))
    .expect("GSettings strings have no embedded NUL");
    bindings(
        c"org.cinnamon.desktop.keybindings.custom-keybinding",
        Some(&path),
    )
    .into_iter()
    .flat_map(|(_, keys)| keys)
    .collect()
}

fn normalized(binding: &str) -> Option<(u32, u32)> {
    // Primary on Linux is Control. Resolve it without opening a display.
    let value: String = binding
        .split_inclusive('>')
        .map(|s| {
            if s.eq_ignore_ascii_case("<primary>") {
                "<Control>"
            } else {
                s
            }
        })
        .collect();
    let (key, mut mods) = parse_accelerator(&value).ok()?;
    // Cinnamon maps Super to Mod4.
    if mods & (1 << 6) != 0 {
        mods = (mods & !(1 << 6)) | (1 << 26);
    }
    Some((key, mods))
}

pub(super) fn check(
    old: &BTreeMap<String, String>,
    new: &BTreeMap<String, String>,
) -> Result<(), String> {
    if !crate::cinnamon::is_cinnamon() {
        return Ok(());
    }
    let changed: BTreeSet<_> = new
        .iter()
        .filter(|(action, value)| old.get(*action) != Some(*value))
        .filter_map(|(_, value)| normalized(value))
        .collect();
    if changed.is_empty() {
        return Ok(());
    }
    let wayland = std::env::var("XDG_SESSION_TYPE").as_deref() == Ok("wayland");
    let schemas = [
        c"org.cinnamon.desktop.keybindings.wm",
        c"org.cinnamon.desktop.keybindings.media-keys",
        c"org.cinnamon.desktop.keybindings",
        c"org.cinnamon.muffin.keybindings",
    ];
    for schema in schemas
        .into_iter()
        .chain(wayland.then_some(c"org.cinnamon.muffin.wayland.keybindings"))
    {
        for (action, mut keys) in bindings(schema, None) {
            if action == "custom-list" {
                keys = keys.iter().flat_map(|id| custom(id)).collect();
            }
            if keys
                .iter()
                .filter_map(|key| normalized(key))
                .any(|key| changed.contains(&key))
            {
                let name = match action.as_str() {
                    "custom-list" => "пользовательская команда",
                    "toggle-maximized" => "развернуть или восстановить окно",
                    "minimize" => "свернуть окно",
                    "close" => "закрыть окно",
                    "terminal" => "открыть терминал",
                    "switch-windows" | "switch-windows-backward" => "переключить окно",
                    "switch-input-source" | "switch-input-source-backward" => "сменить раскладку",
                    "panel-run-dialog" => "выполнить команду",
                    "begin-move" => "переместить окно",
                    "begin-resize" => "изменить размер окна",
                    "logout" => "завершить сеанс",
                    other => other,
                };
                return Err(format!(
                    "Сочетание уже занято в Cinnamon («{name}»). Выберите другое."
                ));
            }
        }
    }
    Ok(())
}
