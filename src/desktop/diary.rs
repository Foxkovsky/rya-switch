//! A single, non-modal GTK diary window. No private strings go through the
//! desktop event queue, command socket, window title or notifications.
#![allow(unsafe_op_in_unsafe_fn)]
use crate::{
    gtk::*,
    records::{Diary, DiaryRevision},
};
use std::{
    cell::RefCell,
    ffi::{CStr, c_char},
    path::Path,
    ptr,
    sync::mpsc,
    time::{Duration, Instant},
};

type Result<T> = std::result::Result<T, String>;

#[link(name = "libgtk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gtk_window_set_transient_for(w: P, parent: P);
    fn gtk_window_set_destroy_with_parent(w: P, set: i32);
    fn gtk_label_set_line_wrap_mode(w: P, mode: i32);
    fn gtk_label_set_yalign(w: P, y: f32);
    fn gtk_entry_set_visibility(w: P, visible: i32);
    fn gtk_entry_set_max_length(w: P, len: i32);
    fn gtk_entry_set_input_purpose(w: P, purpose: i32);
    fn gtk_entry_set_input_hints(w: P, hints: i32);
    fn gtk_check_button_new_with_label(label: *const c_char) -> P;
    fn gtk_toggle_button_get_active(w: P) -> i32;
    fn gtk_widget_set_visible(w: P, show: i32);
    fn gtk_scrolled_window_get_vadjustment(w: P) -> P;
    fn gtk_adjustment_set_value(w: P, val: f64);
    fn gtk_clipboard_get_for_display(d: P, atom: P) -> P;
    fn gtk_clipboard_set_text(board: P, text: *const c_char, n: i32);
}
#[link(name = "libgdk-3.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn gdk_atom_intern_static_string(name: *const c_char) -> P;
}
#[link(name = "libglib-2.0.so.0", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn g_source_remove(id: u32) -> i32;
}

enum Action {
    Open,
    Lock,
    Toggle,
    Search,
    Edited,
    All,
    Previous,
    Next,
    Copy,
    CopyAll,
    Export,
    Save,
    Delete,
    Reset,
    Cancel,
    Confirm,
}

enum Pending {
    Delete,
    Reset(DiaryRevision),
}

thread_local! {
    static WINDOW: RefCell<Option<Window>> = const { RefCell::new(None) };
}

struct Window {
    window: P,
    stack: P,
    status: P,
    gate: P,
    password: P,
    open: P,
    reset: P,
    panels: P,
    lock: P,
    filters: P,
    from: P,
    to: P,
    query: P,
    case: P,
    word: P,
    oldest: P,
    meta: P,
    position: P,
    prev: P,
    next: P,
    body: P,
    scroll: P,
    actions: P,
    delete: P,
    path: P,
    warning: P,
    phrase: P,
    confirm: P,
    cancel: P,
    current: Option<Diary>,
    index: usize,
    pending: Option<Pending>,
    loading: Option<mpsc::Receiver<Result<Diary>>>,
    timer: u32,
    checked: Instant,
}

unsafe fn connect(w: P, signal: &CStr, action: &'static Action) {
    // All actions are immutable static values. GTK never owns a Rust borrow.
    g_signal_connect_data(
        w,
        signal.as_ptr(),
        clicked as *const (),
        ptr::from_ref(action).cast_mut().cast(),
        ptr::null(),
        0,
    );
}

unsafe fn action(parent: P, text: &str, cmd: &'static Action) -> P {
    let b = pack(parent, gtk_button_new_with_label(c(text).as_ptr()), false);
    connect(b, c"clicked", cmd);
    b
}

unsafe fn field(parent: P, placeholder: &str, limit: i32) -> P {
    let w = entry(parent, placeholder);
    gtk_entry_set_input_hints(w, 2); // GTK_INPUT_HINT_NO_SPELLCHECK
    gtk_entry_set_max_length(w, limit);
    w
}

unsafe fn check(parent: P, title: &str) -> P {
    let w = pack(
        parent,
        gtk_check_button_new_with_label(c(title).as_ptr()),
        false,
    );
    connect(w, c"toggled", &Action::Edited);
    w
}

unsafe fn page(stack: P, id: &CStr) -> P {
    let boxed = gtk_box_new(1, 12);
    gtk_stack_add_named(stack, boxed, id.as_ptr());
    boxed
}

impl Window {
    unsafe fn new(parent: P) -> Self {
        let window = gtk_window_new(0);
        gtk_window_set_title(window, c"Layout Switcher · Дневник".as_ptr());
        gtk_window_set_default_size(window, 820, 536);
        gtk_window_set_transient_for(window, parent);
        gtk_window_set_destroy_with_parent(window, 1);
        let root = gtk_box_new(1, 14);
        mark(root, "layout-root", true);
        gtk_container_set_border_width(root, 18);
        gtk_container_add(window, root);
        let head = row(root, 10);
        label(head, "Дневник", "title", true);
        let panels = action(head, "Скрыть панели", &Action::Toggle);
        let lock = action(head, "Закрыть доступ", &Action::Lock);

        let stack = pack(root, gtk_stack_new(), true);
        gtk_stack_set_homogeneous(stack, 0);
        let status = label(root, "", "hint", false);
        gtk_label_set_line_wrap(status, 1);
        gtk_label_set_max_width_chars(status, 76);
        let login = page(stack, c"gate");
        let gate = label(login, "", "section", false);
        let line = row(login, 8);
        let password = field(line, "Пароль просмотра", 1025);
        gtk_entry_set_visibility(password, 0);
        gtk_entry_set_input_purpose(password, 8); // GTK_INPUT_PURPOSE_PASSWORD
        connect(password, c"activate", &Action::Open);
        let open = action(line, "Открыть", &Action::Open);
        mark(open, "primary", true);
        hint(
            login,
            "Если пароль забыт, можно только удалить все записи дневника и его пароль. История буфера останется.",
        );
        let reset = action(row(login, 0), "Сбросить дневник…", &Action::Reset);

        let view = page(stack, c"view");
        let filters = pack(view, gtk_box_new(1, 8), false);
        let dates = row(filters, 8);
        label(dates, "Даты UTC", "section", false);
        let from = field(dates, "ГГГГ-ММ-ДД", 11);
        label(dates, "—", "hint", false);
        let to = field(dates, "По эту дату включительно", 11);
        action(dates, "Все даты", &Action::All);
        let oldest = check(dates, "Сначала старые");
        let find = row(filters, 8);
        let query = field(find, "Найти в записях", 1024);
        for w in [from, to, query] {
            connect(w, c"changed", &Action::Edited);
            connect(w, c"activate", &Action::Search);
        }
        let case = check(find, "Учитывать регистр");
        let word = check(find, "Слово целиком");
        mark(action(find, "Показать", &Action::Search), "primary", true);
        let bar = row(view, 8);
        let position = label(bar, "", "section", true);
        let prev = action(bar, "← Назад", &Action::Previous);
        let next = action(bar, "Дальше →", &Action::Next);
        let meta = label(view, "", "hint", false);
        gtk_label_set_ellipsize(meta, 3);
        let scroll = pack(
            view,
            gtk_scrolled_window_new(ptr::null_mut(), ptr::null_mut()),
            true,
        );
        let body = gtk_label_new(c"".as_ptr());
        gtk_label_set_xalign(body, 0.);
        gtk_label_set_yalign(body, 0.);
        gtk_label_set_line_wrap(body, 1);
        gtk_label_set_line_wrap_mode(body, 2);
        gtk_label_set_max_width_chars(body, 68);
        gtk_container_add(scroll, body);
        let actions = row(view, 8);
        action(actions, "Копировать запись", &Action::Copy);
        action(actions, "Копировать найденное", &Action::CopyAll);
        action(actions, "Экспорт RTF…", &Action::Export);
        let delete = action(actions, "Удалить за период…", &Action::Delete);
        gtk_widget_set_tooltip_text(delete, c"Сначала укажите дату или период.".as_ptr());

        let output = page(stack, c"export");
        label(output, "Экспорт найденных записей", "section", false);
        hint(
            output,
            "Файл RTF будет содержать открытый текст, дату и источник. Укажите полный путь к новому файлу.",
        );
        let path = field(output, "Полный путь к новому файлу .rtf", 4096);
        let buttons = row(output, 8);
        action(buttons, "Отмена", &Action::Cancel);
        action(buttons, "Сохранить RTF", &Action::Save);

        let question = page(stack, c"confirm");
        label(question, "Подтверждение удаления", "section", false);
        let warning = hint(question, "");
        let phrase = field(row(question, 0), "Введите «сброс» или «reset»", 16);
        let buttons = row(question, 8);
        let cancel = action(buttons, "Отмена", &Action::Cancel);
        let confirm = action(buttons, "Удалить", &Action::Confirm);
        mark(confirm, "destructive-action", true);
        g_signal_connect_data(
            window,
            c"destroy".as_ptr(),
            destroyed as *const (),
            ptr::null_mut(),
            ptr::null(),
            0,
        );
        let timer = g_timeout_add(100, tick, window);
        Self {
            window,
            stack,
            status,
            gate,
            password,
            open,
            reset,
            panels,
            lock,
            filters,
            from,
            to,
            query,
            case,
            word,
            oldest,
            meta,
            position,
            prev,
            next,
            body,
            scroll,
            actions,
            delete,
            path,
            warning,
            phrase,
            confirm,
            cancel,
            current: None,
            index: 0,
            pending: None,
            loading: None,
            timer,
            checked: Instant::now(),
        }
    }

    unsafe fn switch(&self, page: &CStr) {
        gtk_stack_set_visible_child_name(self.stack, page.as_ptr());
        for w in [self.panels, self.lock] {
            gtk_widget_set_visible(w, (page == c"view").into());
        }
        set(self.status, "");
    }

    unsafe fn clear_result(&self) {
        for w in [self.meta, self.body, self.position] {
            set(w, "");
        }
        for w in [self.actions, self.prev, self.next] {
            gtk_widget_set_sensitive(w, 0);
        }
    }

    unsafe fn gate(&mut self, auto: bool) -> Result<()> {
        self.current = None;
        self.pending = None;
        self.loading = None;
        self.clear_result();
        for w in [
            self.from,
            self.to,
            self.query,
            self.path,
            self.password,
            self.phrase,
        ] {
            gtk_entry_set_text(w, c"".as_ptr());
        }
        self.switch(c"gate");
        for w in [self.open, self.password, self.reset] {
            gtk_widget_set_sensitive(w, 1);
        }
        let locked = DiaryRevision::snapshot()?.protected();
        gtk_widget_set_visible(self.password, locked.into());
        set(
            self.gate,
            if locked {
                "Для просмотра нужен пароль"
            } else {
                "Локальные записи"
            },
        );
        if auto && !locked {
            self.unlock()?;
        } else {
            gtk_widget_grab_focus(if locked { self.password } else { self.open });
        }
        Ok(())
    }

    unsafe fn unlock(&mut self) -> Result<()> {
        if self.loading.is_some() {
            return Ok(());
        }
        let password = read(self.password);
        gtk_entry_set_text(self.password, c"".as_ptr());
        let (send, recv) = mpsc::channel();
        std::thread::Builder::new()
            .spawn(move || {
                let _ = send.send(Diary::open(password));
            })
            .map_err(|_| "Не удалось начать проверку пароля.")?;
        self.loading = Some(recv);
        for w in [self.open, self.password, self.reset] {
            gtk_widget_set_sensitive(w, 0);
        }
        set(self.status, "Открываем дневник…");
        Ok(())
    }

    unsafe fn poll(&mut self) -> Result<()> {
        if let Some(worker) = &self.loading {
            let result = match worker.try_recv() {
                Ok(v) => v,
                Err(mpsc::TryRecvError::Empty) => return Ok(()),
                Err(_) => Err("Проверка прервана.".into()),
            };
            self.loading = None;
            for w in [self.open, self.password, self.reset] {
                gtk_widget_set_sensitive(w, 1);
            }
            gtk_widget_grab_focus(self.password);
            self.current = Some(result?);
            self.switch(c"view");
            self.panels(true);
            self.search()?;
            gtk_widget_grab_focus(self.query);
        }
        if self.checked.elapsed() >= Duration::from_millis(500) {
            self.checked = Instant::now();
            if let Some(view) = &self.current {
                view.current()?;
            }
        }
        Ok(())
    }

    unsafe fn panels(&self, show: bool) {
        for w in [self.actions, self.filters] {
            gtk_widget_set_visible(w, show.into());
        }
        gtk_button_set_label(
            self.panels,
            if show {
                c"Скрыть панели"
            } else {
                c"Показать панели"
            }
            .as_ptr(),
        );
    }

    fn view(&self) -> Result<&Diary> {
        self.current
            .as_ref()
            .ok_or_else(|| "Откройте дневник заново.".into())
    }

    unsafe fn search(&mut self) -> Result<()> {
        self.clear_result();
        let (from, to, query) = (read(self.from), read(self.to), read(self.query));
        if from.starts_with("--") || to.starts_with("--") {
            return Err("Введите дату в формате ГГГГ-ММ-ДД.".into());
        }
        let mut args = Vec::new();
        if !from.is_empty() {
            args.push(from.as_str());
        }
        if !to.is_empty() {
            if from.is_empty() {
                return Err("Укажите первую дату периода.".into());
            }
            args.push(to.as_str());
        }
        for (w, flag) in [
            (self.case, "--case"),
            (self.word, "--word"),
            (self.oldest, "--oldest"),
        ] {
            if gtk_toggle_button_get_active(w) != 0 {
                args.push(flag);
            }
        }
        self.current
            .as_mut()
            .ok_or("Откройте дневник заново.")?
            .search(&args, &query)?;
        self.index = 0;
        self.render()
    }

    unsafe fn render(&self) -> Result<()> {
        let view = self.view()?;
        let n = view.count();
        set(self.status, "");
        if n == 0 {
            self.clear_result();
            set(self.position, "Подходящих записей нет");
            return Ok(());
        }
        let (meta, text) = view.item(self.index)?;
        set(self.position, &format!("Запись {} из {n}", self.index + 1));
        set(self.meta, &format!("№ {meta}"));
        set(self.body, text);
        gtk_adjustment_set_value(gtk_scrolled_window_get_vadjustment(self.scroll), 0.);
        gtk_widget_set_sensitive(self.actions, 1);
        gtk_widget_set_sensitive(self.delete, view.period().is_some().into());
        gtk_widget_set_sensitive(self.prev, (self.index > 0).into());
        gtk_widget_set_sensitive(self.next, (self.index + 1 < n).into());
        Ok(())
    }

    unsafe fn request(&mut self, reset: bool) -> Result<()> {
        let (pending, message) = if reset {
            (Pending::Reset(DiaryRevision::snapshot()?),
                "Все записи дневника, локальный ключ и пароль будут удалены без восстановления. Новая запись отключится. История буфера сохранится. Для подтверждения введите «сброс» или «reset».".into())
        } else {
            let view = self.view()?;
            let (from, to) = view.period().ok_or("Для удаления выберите даты.")?;
            (
                Pending::Delete,
                format!(
                    "Удалить найденные записи за {from} — {to} по UTC? Количество — {}. Это действие нельзя отменить. Остальные записи и пароль сохранятся.",
                    view.count()
                ),
            )
        };
        self.pending = Some(pending);
        self.switch(c"confirm");
        set(self.warning, &message);
        gtk_entry_set_text(self.phrase, c"".as_ptr());
        gtk_widget_set_visible(self.phrase, reset.into());
        gtk_button_set_label(
            self.confirm,
            if reset {
                c"Сбросить дневник"
            } else {
                c"Удалить записи"
            }
            .as_ptr(),
        );
        gtk_widget_grab_focus(if reset { self.phrase } else { self.cancel });
        Ok(())
    }

    unsafe fn handle(&mut self, action: &Action) -> Result<()> {
        use Action::*;
        match action {
            Open => self.unlock()?,
            Lock => self.gate(false)?,
            Toggle => self.panels(gtk_widget_get_visible(self.filters) == 0),
            Edited => {
                self.clear_result();
                set(self.status, "Нажмите «Показать», чтобы применить фильтры.");
            }
            All => {
                for w in [self.from, self.to] {
                    gtk_entry_set_text(w, c"".as_ptr());
                }
                self.search()?;
            }
            Search => self.search()?,
            Previous | Next => {
                self.index = if matches!(action, Next) {
                    self.index + 1
                } else {
                    self.index.saturating_sub(1)
                };
                self.render()?;
            }
            Copy | CopyAll => {
                self.view()?
                    .copy(matches!(action, Copy).then_some(self.index), |s| {
                        let board = gtk_clipboard_get_for_display(
                            gdk_display_get_default(),
                            gdk_atom_intern_static_string(c"CLIPBOARD".as_ptr()),
                        );
                        if board.is_null() {
                            return Err("Системный буфер недоступен.".into());
                        }
                        gtk_clipboard_set_text(board, s.as_ptr().cast(), s.len() as i32);
                        Ok(())
                    })?;
                set(self.status, "Скопировано в системный буфер обмена.");
            }
            Export => {
                self.switch(c"export");
                gtk_widget_grab_focus(self.path);
            }
            Save => {
                let message = self.view()?.export(Path::new(&read(self.path)))?;
                self.switch(c"view");
                set(self.status, &message);
            }
            Reset | Delete => self.request(matches!(action, Reset))?,
            Cancel => {
                self.pending = None;
                gtk_entry_set_text(self.phrase, c"".as_ptr());
                if self.current.is_some() {
                    self.switch(c"view");
                } else {
                    self.gate(false)?;
                }
            }
            Confirm => {
                let message = match self.pending.as_ref().ok_or("Повторите подтверждение.")?
                {
                    Pending::Reset(revision) => {
                        if !matches!(read(self.phrase).to_lowercase().as_str(), "сброс" | "reset")
                        {
                            return Err("Для сброса введите «сброс» или «reset».".into());
                        }
                        revision.reset()?
                    }
                    Pending::Delete => self.view()?.delete()?,
                };
                self.gate(false)?;
                set(self.status, &message);
            }
        }
        Ok(())
    }

    unsafe fn error(&mut self, reason: &str) {
        if self.current.as_ref().is_some_and(|v| v.current().is_err()) {
            let _ = self.gate(false);
        }
        set(self.status, reason);
    }
}

// GTK may synchronously emit "changed" while we clear form controls.
// Ignore those nested notifications, not the next user action.
unsafe extern "C" fn clicked(_: P, cmd: P) {
    WINDOW.with(|slot| {
        if let Ok(mut state) = slot.try_borrow_mut()
            && let Some(view) = state.as_mut()
            && let Err(e) = view.handle(&*cmd.cast::<Action>())
        {
            view.error(&e);
        }
    })
}

unsafe extern "C" fn tick(w: P) -> i32 {
    WINDOW.with(|slot| {
        let Ok(mut state) = slot.try_borrow_mut() else {
            return 1;
        };
        let Some(view) = state.as_mut().filter(|v| v.window == w) else {
            return 0;
        };
        if let Err(e) = view.poll() {
            view.error(&e);
        }
        1
    })
}

unsafe extern "C" fn destroyed(_: P, _: P) {
    if let Some(view) = WINDOW.take() {
        g_source_remove(view.timer);
    }
}

pub(super) unsafe fn show(parent: P) {
    WINDOW.with_borrow_mut(|state| {
        let view = state.get_or_insert_with(|| Window::new(parent));
        if gtk_widget_get_visible(view.window) == 0 {
            gtk_widget_show_all(view.window);
            if let Err(e) = view.gate(true) {
                view.error(&e);
            }
        }
        gtk_window_present(view.window);
    })
}
