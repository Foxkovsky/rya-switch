//! Two steps, with a separate confirmation button and no default response.
#![allow(unsafe_op_in_unsafe_fn)]
use crate::{actions, gtk::*};
use std::ffi::c_char;

unsafe extern "C" {
    fn gtk_dialog_new() -> P;
    fn gtk_dialog_get_content_area(dialog: P) -> P;
    fn gtk_dialog_add_button(dialog: P, title: *const c_char, id: i32) -> P;
    fn gtk_window_set_transient_for(dialog: P, parent: P);
    fn gtk_window_set_destroy_with_parent(dialog: P, enabled: i32);
    fn gtk_window_set_modal(dialog: P, modal: i32);
    fn gtk_label_set_line_wrap_mode(label: P, mode: i32);
    fn gtk_widget_show(widget: P);
    fn gtk_widget_destroy(widget: P);
}

struct Dialog {
    address: P,
    preview: P,
    note: P,
    next: P,
    cancel: P,
    confirm: P,
    reviewed: Option<String>,
}

const PREVIEW: i32 = 1;
const DRAFT: i32 = 2;

unsafe extern "C" fn respond(window: P, response: i32, data: P) {
    let d = &mut *data.cast::<Dialog>();
    match response {
        PREVIEW if d.reviewed.is_none() => {
            let link = read(d.address);
            if !actions::valid_link(&link) {
                set(
                    d.note,
                    "Укажите адрес вида https://домен/layout-switcher латиницей, без параметров и данных доступа.",
                );
                gtk_widget_grab_focus(d.address);
                return;
            }
            set(d.preview, &link);
            d.reviewed = Some(link);
            gtk_widget_hide(d.address);
            gtk_widget_hide(d.next);
            gtk_widget_show(d.preview);
            set(
                d.note,
                "Подтвердите, что страница общедоступна. В черновике будет только эта ссылка. Получателя вы выберете в почтовой программе.",
            );
            gtk_widget_show(d.confirm);
            gtk_widget_grab_focus(d.cancel);
            return;
        }
        DRAFT => {
            if let Some(link) = d.reviewed.take() {
                enqueue_draft(&link);
            }
        }
        _ => {}
    }
    gtk_widget_destroy(window);
}

unsafe extern "C" fn release(data: P, _: P) {
    drop(Box::from_raw(data.cast::<Dialog>()));
}

pub(super) unsafe fn show(parent: P) {
    let window = gtk_dialog_new();
    gtk_window_set_transient_for(window, parent);
    gtk_window_set_destroy_with_parent(window, 1);
    gtk_window_set_modal(window, 1);
    gtk_window_set_title(window, c"Поделиться приложением".as_ptr());
    gtk_window_set_default_size(window, 480, -1);
    let body = pack(
        gtk_dialog_get_content_area(window),
        gtk_box_new(1, 12),
        true,
    );
    gtk_container_set_border_width(body, 18);
    label(body, "Публичная страница Layout Switcher", "section", false);
    let address = entry(row(body, 0), "https://домен/layout-switcher");
    let preview = label(body, "", "", false);
    gtk_label_set_line_wrap(preview, 1);
    gtk_label_set_max_width_chars(preview, 46);
    gtk_label_set_line_wrap_mode(preview, 2);
    let note = hint(
        body,
        "Если проект опубликован, укажите его общедоступную страницу. Адрес не сохраняется. Доступность сайта не проверяется.",
    );
    let cancel = gtk_dialog_add_button(window, c"Отмена".as_ptr(), -6);
    let next = gtk_dialog_add_button(window, c"Предпросмотр".as_ptr(), PREVIEW);
    let confirm = gtk_dialog_add_button(window, c"Подтвердить и открыть черновик".as_ptr(), DRAFT);
    let state = Box::new(Dialog {
        address,
        preview,
        note,
        next,
        cancel,
        confirm,
        reviewed: None,
    });
    g_signal_connect_data(
        window,
        c"response".as_ptr(),
        respond as *const (),
        Box::into_raw(state).cast(),
        release as *const (),
        0,
    );
    gtk_widget_show_all(window);
    gtk_widget_hide(preview);
    gtk_widget_hide(confirm);
    gtk_widget_grab_focus(address);
    gtk_window_present(window);
}
