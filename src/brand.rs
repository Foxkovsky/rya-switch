//! GTK, the panel and notifications use the same rendered hicolor files.
//! Embed them for cargo run, unpacked archives and systems without an icon cache.
#![allow(unsafe_op_in_unsafe_fn)]
use crate::gtk::{P, g_object_unref, gtk_image_new_from_icon_name, gtk_window_set_icon_name};
use std::{ffi::c_char, ptr, slice, sync::OnceLock};

struct Icon {
    size: usize,
    png: &'static [u8],
    rgba: OnceLock<Vec<u8>>,
}
macro_rules! icons {
    ($($size:literal),*) => {[$(Icon {
        size: $size,
        png: include_bytes!(concat!("../assets/icons/hicolor/", stringify!($size), "x",
            stringify!($size), "/apps/layout-switcher.png")),
        rgba: OnceLock::new(),
    }),*]};
}
static ICONS: [Icon; 9] = icons!(16, 22, 24, 32, 48, 64, 128, 256, 512);

unsafe extern "C" {
    fn g_set_prgname(name: *const c_char);
    fn g_set_application_name(name: *const c_char);
    fn gdk_set_program_class(name: *const c_char);
    fn g_list_prepend(list: P, value: P) -> P;
    fn g_list_free(list: P);
    fn g_memory_input_stream_new_from_data(buf: *const u8, len: isize, destroy: P) -> P;
    fn gdk_pixbuf_new_from_stream(stream: P, cancel: P, error: P) -> P;
    fn gdk_pixbuf_get_width(pixbuf: P) -> i32;
    fn gdk_pixbuf_get_height(pixbuf: P) -> i32;
    fn gdk_pixbuf_get_n_channels(pixbuf: P) -> i32;
    fn gdk_pixbuf_get_rowstride(pixbuf: P) -> i32;
    fn gdk_pixbuf_read_pixels(pixbuf: P) -> *const u8;
    fn gtk_window_set_default_icon_list(icons: P);
    fn gtk_window_set_default_icon_name(name: *const c_char);
    fn gtk_window_set_icon(window: P, pixbuf: P);
    fn gtk_image_new_from_pixbuf(pixbuf: P) -> P;
    fn gtk_header_bar_new() -> P;
    fn gtk_header_bar_set_show_close_button(bar: P, enabled: i32);
    fn gtk_header_bar_set_custom_title(bar: P, title: P);
    fn gtk_header_bar_set_has_subtitle(bar: P, value: i32);
    fn gtk_window_set_titlebar(window: P, bar: P);
    fn gdk_pixbuf_get_from_surface(surface: P, x: i32, y: i32, width: i32, height: i32) -> P;
}

#[link(name = "libcairo.so.2", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn cairo_image_surface_create_from_png_stream(
        read: unsafe extern "C" fn(P, *mut u8, u32) -> i32,
        data: P,
    ) -> P;
    fn cairo_surface_status(surface: P) -> i32;
    fn cairo_surface_destroy(surface: P);
}

// This only decodes trusted, embedded PNGs. Some GdkPixbuf versions rely
// on an external image loader which can be unavailable in a sandbox.
unsafe extern "C" fn read_png(data: P, dest: *mut u8, count: u32) -> i32 {
    let bytes = &mut *data.cast::<&[u8]>();
    let Some((head, tail)) = bytes.split_at_checked(count as usize) else {
        return 10; // CAIRO_STATUS_READ_ERROR
    };
    if !head.is_empty() {
        ptr::copy_nonoverlapping(head.as_ptr(), dest, head.len());
    }
    *bytes = tail;
    0
}

impl Icon {
    unsafe fn fallback(&self) -> P {
        let mut bytes = self.png;
        let surface = cairo_image_surface_create_from_png_stream(read_png, (&raw mut bytes).cast());
        let n = self.size as i32;
        let pixbuf = if cairo_surface_status(surface) == 0 {
            gdk_pixbuf_get_from_surface(surface, 0, 0, n, n)
        } else {
            ptr::null_mut()
        };
        cairo_surface_destroy(surface);
        pixbuf
    }

    unsafe fn decode(&self) -> P {
        let stream = g_memory_input_stream_new_from_data(
            self.png.as_ptr(),
            self.png.len() as isize,
            ptr::null_mut(),
        );
        let image = gdk_pixbuf_new_from_stream(stream, ptr::null_mut(), ptr::null_mut());
        g_object_unref(stream);
        if image.is_null() {
            self.fallback()
        } else {
            image
        }
    }

    fn pixels(&self) -> Vec<u8> {
        unsafe {
            let image = self.decode();
            if image.is_null() {
                return Vec::new();
            }
            let data = gdk_pixbuf_read_pixels(image);
            let stride = gdk_pixbuf_get_rowstride(image) as usize;
            let mut out = vec![0; self.size * self.size * 4];
            if !data.is_null()
                && gdk_pixbuf_get_width(image) as usize == self.size
                && gdk_pixbuf_get_height(image) as usize == self.size
                && gdk_pixbuf_get_n_channels(image) == 4
            {
                for (i, row) in out.chunks_exact_mut(self.size * 4).enumerate() {
                    row.copy_from_slice(slice::from_raw_parts(data.add(i * stride), row.len()));
                }
            }
            g_object_unref(image);
            out
        }
    }
}

fn icon(size: usize) -> &'static Icon {
    ICONS
        .iter()
        .find(|i| i.size == size)
        .expect("bundled icon size")
}

pub(crate) fn rgba(size: usize) -> Vec<u8> {
    let i = icon(size);
    if let Some(pixels) = i.rgba.get() {
        return pixels.clone();
    }
    let pixels = i.pixels();
    if pixels.is_empty() {
        // Keep the panel's status marks visible. Retry decoding on the next change.
        return [12, 21, 35, 255].repeat(size * size);
    }
    i.rgba.get_or_init(|| pixels).clone()
}

// Only the desktop process may set global defaults. The GTK module shares
// the editor's process and must leave its application identity untouched.
pub unsafe fn identify() {
    g_set_prgname(c"layout-switcher".as_ptr());
    g_set_application_name(c"Layout Switcher".as_ptr());
}

pub unsafe fn install_defaults() {
    // GTK initialisation derives a capitalised class from the process name.
    gdk_set_program_class(c"layout-switcher".as_ptr());
    let mut list = ptr::null_mut();
    let mut decoded = Vec::new();
    for i in ICONS.iter().rev() {
        let image = i.decode();
        if !image.is_null() {
            list = g_list_prepend(list, image);
            decoded.push(image);
        }
    }
    if list.is_null() {
        gtk_window_set_default_icon_name(c"layout-switcher".as_ptr());
    } else {
        gtk_window_set_default_icon_list(list);
        g_list_free(list);
        for image in decoded {
            g_object_unref(image);
        }
    }
}

pub unsafe fn image(size: usize) -> P {
    let pixbuf = icon(size).decode();
    if pixbuf.is_null() {
        return gtk_image_new_from_icon_name(c"layout-switcher".as_ptr(), 6);
    }
    let image = gtk_image_new_from_pixbuf(pixbuf);
    g_object_unref(pixbuf);
    image
}

/// Cinnamon's server-side frame can omit the icon. Keep the desktop's
/// decoration layout and theme, with a small mark in the GTK title.
pub unsafe fn titlebar(window: P) {
    use crate::gtk::*;
    let bar = gtk_header_bar_new();
    gtk_header_bar_set_show_close_button(bar, 1);
    gtk_header_bar_set_has_subtitle(bar, 0);
    let title = gtk_box_new(0, 7);
    pack(title, image(32), false);
    label(title, "Layout Switcher", "title", false);
    gtk_header_bar_set_custom_title(bar, title);
    gtk_window_set_titlebar(window, bar);
    gtk_widget_show_all(bar);
}

pub unsafe fn dialog_icon(window: P) {
    let pixbuf = icon(48).decode();
    if pixbuf.is_null() {
        gtk_window_set_icon_name(window, c"layout-switcher".as_ptr());
    } else {
        gtk_window_set_icon(window, pixbuf);
        g_object_unref(pixbuf);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn embedded_png_is_readable_without_external_helpers() {
        for i in &ICONS {
            unsafe {
                let image = i.fallback();
                assert!(!image.is_null());
                assert_eq!(gdk_pixbuf_get_width(image) as usize, i.size);
                assert_eq!(gdk_pixbuf_get_height(image) as usize, i.size);
                assert_eq!(gdk_pixbuf_get_n_channels(image), 4);
                assert_eq!(*gdk_pixbuf_read_pixels(image).add(3), 0);
                g_object_unref(image);
            }
        }
    }

    #[test]
    fn every_size_has_transparent_corners_and_both_letters() {
        for i in &ICONS {
            let n = i.size;
            let data = rgba(n);
            assert_eq!(data.len(), n * n * 4);
            for corner in [0, n - 1, n * (n - 1), n * n - 1] {
                assert_eq!(data[4 * corner + 3], 0);
            }
            for rgb in [[112u8, 232, 203], [255, 202, 128]] {
                assert!(
                    data.as_chunks::<4>()
                        .0
                        .iter()
                        .any(|p| p[3] == 255
                            && p[..3].iter().zip(rgb).all(|(a, b)| a.abs_diff(b) < 12)),
                    "missing {rgb:?} at {n}px"
                );
            }
        }
    }
}
