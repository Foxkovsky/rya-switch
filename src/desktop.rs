//! GTK and the command socket share one event loop. No user text is persisted here.
#![allow(unsafe_op_in_unsafe_fn)]
mod diary;
mod share;
mod view;
use crate::{
    actions,
    config::{self, Config},
    editor,
    gtk::*,
    ipc, tray,
};
use std::{
    io::Write,
    os::{fd::AsRawFd, unix::net::UnixListener},
    ptr,
    sync::mpsc,
    time::{Duration, Instant},
};
use view::View;

#[derive(Default)]
struct UpdateSchedule(Option<Instant>);
impl UpdateSchedule {
    fn due(&self, now: Instant, enabled: bool, busy: bool) -> bool {
        enabled
            && !busy
            && self.0.is_none_or(|last| {
                now.saturating_duration_since(last) >= Duration::from_secs(86_400)
            })
    }
    fn started(&mut self, now: Instant) {
        self.0 = Some(now);
    }
}

struct Desktop {
    socket: UnixListener,
    view: View,
    tray: tray::Tray,
    cfg: Config,
    changes: config::ProfileChanges,
    paused: bool,
    epoch: u64,
    quitting: bool,
    layout: String,
    undo: Option<(String, String)>,
    last_tick: Instant,
    available: Option<bool>,
    schedule: UpdateSchedule,
    worker: Option<mpsc::Receiver<Result<String, String>>>,
    invalid: bool,
    pending_import: Option<String>,
    input: crate::system_input::SystemInput,
}
pub fn serve() -> Result<(), String> {
    let socket = ipc::listen().map_err(|e| e.to_string())?;
    crate::records::init_history_memory();
    let mut changes = config::ProfileChanges::default();
    let cfg = changes.poll()?.unwrap_or_default();
    // The address of the state is stable until gtk_main returns. No other thread
    // touches widgets or enters the timeout callback.
    unsafe {
        crate::brand::identify();
        if gtk_init_check(ptr::null_mut(), ptr::null_mut()) == 0 {
            return Err("GTK не удалось подключиться к дисплею".into());
        }
        crate::brand::install_defaults();
        let mut d = Box::new(Desktop {
            socket,
            view: View::new(),
            tray: tray::Tray::new(),
            cfg,
            changes,
            paused: false,
            epoch: 0,
            quitting: false,
            layout: editor::language().unwrap_or("—").into(),
            undo: None,
            last_tick: Instant::now(),
            available: None,
            schedule: UpdateSchedule::default(),
            worker: None,
            invalid: false,
            pending_import: None,
            input: Default::default(),
        });
        d.view.populate(&d.cfg, None);
        d.render();
        d.query();
        g_unix_fd_add(d.socket.as_raw_fd(), 1, readable, (&raw mut *d).cast());
        g_timeout_add(20, tick, (&raw mut *d).cast());
        gtk_main();
    }
    Ok(())
}
// Process socket requests on readiness rather than holding a key event
// until the next UI refresh. Both sources run on the same GTK thread.
unsafe extern "C" fn readable(_: i32, _: i32, raw: P) -> i32 {
    let app = &mut *raw.cast::<Desktop>();
    app.receive();
    if app.quitting {
        gtk_main_quit();
        0
    } else {
        1
    }
}
unsafe extern "C" fn tick(raw: P) -> i32 {
    let app = &mut *raw.cast::<Desktop>();
    app.tick();
    if app.quitting {
        gtk_main_quit();
        0
    } else {
        1
    }
}
impl Desktop {
    unsafe fn receive(&mut self) {
        for _ in 0..8 {
            let Some((cmd, mut client)) = ipc::receive(&self.socket) else {
                break;
            };
            let reply = match cmd.as_str() {
                _ if cmd.starts_with("layout ") => {
                    ipc::layout(&cmd, self.paused || self.quitting, self.epoch)
                }
                _ if cmd.starts_with("shared-layout ") => {
                    ipc::shared_layout(&cmd, self.paused || self.quitting, self.epoch)
                }
                _ if cmd.starts_with("history-memory ") => {
                    crate::records::history_memory(&cmd, self.paused || self.quitting)
                }
                "xed-error" => {
                    self.view.message(
                        "Не удалось открыть Xed. Проверьте установку редактора и модуля GTK.",
                    );
                    "ok".to_owned()
                }
                "system-state" => {
                    crate::system_input::state(self.paused || self.quitting, self.epoch)
                }
                "bridge-state" => crate::bridge::state(self.paused || self.quitting, self.epoch),
                "enabled" => ipc::enabled(self.paused || self.quitting, self.epoch),
                "headless" => {
                    "Ошибка. Активна графическая версия. Сначала выполните layout-switcher stop."
                        .into()
                }
                "show" | "settings" | "start" | "status" | "pause" | "resume" | "stop"
                | "search" | "share" | "diary-view" | "toggle-pause" | "toggle-auto"
                | "toggle-sound" => {
                    self.dispatch(&cmd);
                    if self.quitting {
                        "Остановлен".to_string()
                    } else {
                        self.summary()
                    }
                }
                _ if cmd.starts_with("find ") && !self.paused && !self.quitting => {
                    let q = &cmd[5..];
                    if q.len() > 4096 || q.chars().any(char::is_control) {
                        "Недопустимый запрос".to_owned()
                    } else {
                        // The caller waits for EOF. A cold GTK window can take
                        // longer to map than the editor's 90 ms IPC budget.
                        let accepted = client.write_all(b"ok").is_ok();
                        drop(client);
                        if accepted {
                            quiet(|| write(self.view.query, ""));
                            self.view.show("search");
                            write(self.view.query, q);
                            self.query();
                            gtk_editable_set_position(self.view.query, -1);
                        }
                        continue;
                    }
                }
                _ if crate::cinnamon::activation_event(&cmd) => continue,
                _ if cmd.starts_with("event ") => {
                    let event = &cmd[6..];
                    self.tray.key_activity();
                    if !self.paused
                        && matches!(
                            event,
                            "undo" | "convert" | "expand" | "auto" | "key" | "typo"
                        )
                    {
                        // Honour a just-written CLI notification setting without
                        // re-reading the profile on ordinary keystrokes.
                        if event == "auto" {
                            self.reload();
                        }
                        let _ = tray::play(&self.cfg, event);
                        if event == "auto" && self.cfg.notify_corrections() {
                            self.tray.notify(tray::Notice::Corrected);
                        }
                    }
                    "ok".to_string()
                }
                _ => "Команда недоступна".into(),
            };
            let _ = client.write_all(reply.as_bytes());
        }
    }
    unsafe fn tick(&mut self) {
        for cmd in take() {
            self.dispatch(&cmd)
        }
        while let Some(cmd) = self.tray.poll() {
            self.dispatch(&cmd)
        }
        if self.last_tick.elapsed() >= Duration::from_millis(250) {
            self.last_tick = Instant::now();
            self.reload();
            if self
                .input
                .update(!self.invalid && self.cfg.enabled("system-input"))
            {
                self.render();
            }
            let lang = editor::language().unwrap_or("—");
            if lang != self.layout {
                let changed = self.layout != "—" && lang != "—";
                self.layout = lang.to_owned();
                if !self.paused && changed {
                    let _ = tray::play(&self.cfg, if lang == "RU" { "ru" } else { "en" });
                }
                self.render();
            }
            self.tray.update(&self.cfg, self.paused, &self.layout);
            let available = self.tray.available();
            if self.available != Some(available) {
                self.available = Some(available);
                let mut hint = if available {
                    "Значок доступен в системном трее."
                } else {
                    "Трей недоступен. Используйте меню приложений или команду layout-switcher show."
                }
                .to_owned();
                if !self.tray.can_float() {
                    hint.push_str(" Плавающий индикатор недоступен. Для него нужна поддержка GTK Layer Shell.");
                }
                set(self.view.no_tray, &hint);
                self.view.message(if available {
                    "Изменения сохраняются автоматически"
                } else {
                    "Трей недоступен · Открыть окно снова можно командой layout-switcher show"
                });
            }
            if let Some(r) = &self.worker
                && let Ok(result) = r.try_recv()
            {
                self.worker = None;
                self.view.message(&result.unwrap_or_else(|e| e));
            }
            if let Some(message) = crate::cinnamon::activation_notice() {
                self.view.message(message);
            }
            if self.schedule.due(
                Instant::now(),
                self.cfg.enabled("updates"),
                self.worker.is_some(),
            ) {
                self.dispatch("updates");
            }
        }
    }
    unsafe fn reload(&mut self) {
        match self.changes.poll() {
            Ok(cfg) => {
                if self.invalid {
                    self.view.message("Настройки восстановлены.");
                    self.invalid = false;
                }
                if let Some(cfg) = cfg
                    && cfg != self.cfg
                {
                    let old = std::mem::replace(&mut self.cfg, cfg);
                    self.view.populate(&self.cfg, Some(&old));
                    self.render();
                    self.query();
                }
            }
            Err(_) => {
                if !self.invalid && self.cfg.enabled("notifications") {
                    self.tray.notify(tray::Notice::BadProfile);
                }
                self.invalid = true;
                self.view
                    .message("Не удалось прочитать профиль. Сохранены последние рабочие значения.");
            }
        }
    }
    fn summary(&self) -> String {
        format!(
            "{} · {} · авто {} · трей {} · окно {}{}{} · PID {}",
            if self.paused {
                "Пауза"
            } else {
                "Работает"
            },
            self.layout,
            if self.cfg.enabled("auto") {
                "вкл"
            } else {
                "выкл"
            },
            if self.tray.available() {
                "есть"
            } else {
                "недоступен"
            },
            if unsafe { gtk_widget_get_visible(self.view.window) } != 0 {
                "открыто"
            } else {
                "скрыто"
            },
            crate::cinnamon::status_suffix(),
            self.input.status(),
            std::process::id()
        )
    }
    unsafe fn render(&mut self) {
        let v = &self.view;
        let mut state = if self.paused {
            "Ⅱ   На паузе"
        } else {
            "●   Работает"
        }
        .to_owned();
        if self.cfg.enabled("diary") {
            state.push_str(if self.cfg.enabled("diary-on-copy") {
                "\nДневник при копировании"
            } else {
                "\nДневник вручную"
            });
        }
        if self.cfg.enabled("history") {
            state.push_str(if self.cfg.enabled("history-persist") {
                "\nИстория на диске"
            } else {
                "\nИстория в памяти"
            });
        }
        if let Some(message) = self.input.status().strip_prefix(" · ") {
            state.push('\n');
            state.push_str(message);
        }
        set(v.status, &state);
        mark(v.status, "running", !self.paused);
        gtk_button_set_label(
            v.pause,
            c(if self.paused {
                "Возобновить"
            } else {
                "Приостановить"
            })
            .as_ptr(),
        );
        mark(v.en, "current", self.layout == "EN");
        mark(v.ru, "current", self.layout == "RU");
        let lang = match self.layout.as_str() {
            "RU" => "Активна русская",
            "EN" => "Активна английская",
            _ => "Системный язык не определён",
        };
        let en = if self.cfg.get("layout-en") == "us" {
            "США"
        } else {
            "Британия"
        };
        let ru = if self.cfg.get("layout-ru") == "ru" {
            "ЙЦУКЕН"
        } else {
            "Русская Mac"
        };
        set(v.pair, &format!("{lang}   ·   {en} / {ru}"));
        self.tray.update(&self.cfg, self.paused, &self.layout);
        self.preview();
    }
    fn excluded(&self, manual: bool) -> bool {
        self.cfg
            .lists
            .get("exceptions")
            .and_then(|m| m.get("layout-switcher"))
            .is_some_and(|s| s == "all" || !manual)
    }
    unsafe fn preview(&self) {
        let input = read(self.view.sample);
        let line = if self.paused {
            "Проверка приостановлена".into()
        } else if self.excluded(false) {
            "Автоматика отключена для этого окна".into()
        } else if !self.cfg.enabled("hints") {
            String::new()
        } else if input.is_empty() {
            "Пример     ghbdtn  →  привет".into()
        } else {
            let (out, l) = actions::preview(&self.cfg, &input, &self.layout, false);
            if out == input {
                "Без изменений".into()
            } else {
                format!("→   {out}     ·     {l}")
            }
        };
        set(self.view.result, &line);
    }
    unsafe fn query(&self) {
        let q = read(self.view.query);
        let preview = actions::search_text(&q, self.cfg.get("search-site")).unwrap_or_else(|s| s);
        set(
            self.view.recipient,
            &format!("{}  ·  {}", self.cfg.get("search-engine"), preview),
        );
        let choices = actions::suggestions(&q);
        let active = !choices.is_empty();
        gtk_widget_set_sensitive(self.view.suggestion, active.into());
        let hint = choices
            .first()
            .and_then(|s| s.split_whitespace().last())
            .unwrap_or("подсказка");
        gtk_button_set_label(self.view.suggestion, c(&format!("＋ {hint}")).as_ptr());
    }
    fn worker(
        &mut self,
        f: impl FnOnce() -> Result<String, String> + Send + 'static,
    ) -> Result<(), String> {
        if self.worker.is_some() {
            return Err("Дождитесь завершения предыдущей команды.".into());
        }
        let (tx, rx) = mpsc::channel();
        self.worker = Some(rx);
        std::thread::spawn(move || {
            let _ = tx.send(f());
        });
        Ok(())
    }
    unsafe fn save(&mut self, args: &[&str]) -> Result<(), String> {
        let result = config::command(&args.iter().map(|s| s.to_string()).collect::<Vec<_>>());
        let response = result.inspect_err(|_| self.view.populate(&self.cfg, None))?;
        self.reload();
        self.view.message(if args.first() == Some(&"learn") {
            &response
        } else {
            "Изменения сохранены"
        });
        Ok(())
    }
    unsafe fn dispatch(&mut self, cmd: &str) {
        if let Err(e) = self.command(cmd) {
            self.view.message(&e)
        }
    }
    unsafe fn command(&mut self, cmd: &str) -> Result<(), String> {
        if cmd != "import" {
            self.pending_import = None;
        }
        let v = &self.view;
        match cmd {
            "status" | "start" => self.reload(),
            "show" => v.show("home"),
            "diary-view" => diary::show(v.window),
            "share" => {
                v.show("profile");
                share::show(v.window);
            }
            _ if cmd.starts_with("draft/") => {
                let link = cmd["draft/".len()..].to_owned();
                self.worker(move || actions::draft(&link))?;
            }
            "shortcuts" => {
                self.save(&["shortcuts"])?;
                select(self.view.list, "hotkeys");
                self.view.reload_list(&self.cfg);
                self.view
                    .message("Сочетания настроены. Проверьте назначения в списке.");
            }
            "open-xed" => {
                if self.paused {
                    return Err("Сначала возобновите работу переключателя.".into());
                }
                let exe = std::env::current_exe().map_err(|e| e.to_string())?;
                if !exe.with_file_name("liblayout_switcher.so").is_file() {
                    return Err("Рядом с программой отсутствует модуль GTK 3.".into());
                }
                let mut child = std::process::Command::new(exe)
                    .args(["run", "--", "xed", "--standalone"])
                    .stdin(std::process::Stdio::null())
                    .stdout(std::process::Stdio::null())
                    .stderr(std::process::Stdio::null())
                    .spawn()
                    .map_err(|_| "Не удалось запустить редактор.")?;
                // run contacts this service. Keep the GTK thread free for IPC.
                std::thread::spawn(move || {
                    if !child.wait().is_ok_and(|code| code.success()) {
                        let _ = ipc::send("xed-error");
                    }
                });
                v.message("Редактор Xed запускается в отдельном окне.");
            }
            "settings" | "search" | "help" | "profile" => v.show(cmd),
            "stop" => self.quitting = true,
            "pause" | "resume" | "toggle-pause" => {
                let paused = cmd == "pause" || (cmd == "toggle-pause" && !self.paused);
                if paused != self.paused {
                    self.reload();
                    self.paused = paused;
                    self.epoch += 1;
                    self.undo = None;
                    self.render();
                    if self.cfg.enabled("notifications") {
                        self.tray.notify(if paused {
                            tray::Notice::Paused
                        } else {
                            tray::Notice::Resumed
                        });
                    }
                }
            }
            "toggle-auto" | "toggle-sound" => {
                self.reload();
                let key = if cmd == "toggle-auto" {
                    "auto"
                } else {
                    "sounds"
                };
                let state = if self.cfg.enabled(key) {
                    "false"
                } else {
                    "true"
                };
                self.save(&["set", key, state])?;
            }
            "toggle-layout" => {
                let target = match editor::language() {
                    Some("EN") => Some("RU"),
                    Some("RU") => Some("EN"),
                    _ => None,
                };
                if !target.is_some_and(editor::switch) {
                    v.message(
                        "Убедитесь, что доступны RU и EN. Нужен X11 или служба раскладок Cinnamon.",
                    );
                }
            }
            "list" => {
                quiet(|| select(v.items, ""));
                v.reload_list(&self.cfg);
            }
            "word-preview" => v.words.preview(&self.cfg),
            "word-pick" => v.words.pick(),
            "learn-word" if selected(v.list) == "words" => {
                let (word, _) = config::personal_word(&read(v.words.input))?;
                if self
                    .cfg
                    .lists
                    .get("words")
                    .is_some_and(|m| m.contains_key(&word))
                {
                    return Err(format!("«{word}» уже есть в словаре."));
                }
                self.save(&["learn", &word])?;
                write(self.view.words.input, "");
                gtk_widget_grab_focus(self.view.words.input);
            }
            "forget-word" if selected(v.list) == "words" => {
                let word = selected(v.words.items);
                if word.is_empty() {
                    return Err("Выберите слово для удаления.".into());
                }
                self.save(&["remove", "words", &word])?;
                self.view.message(&format!("Из словаря удалено «{word}»."));
            }
            "pick" => v.pick(&self.cfg),
            "new" => {
                select(v.items, "");
                v.pick(&self.cfg);
                gtk_widget_grab_focus(v.key);
            }
            "put" | "remove" if selected(v.list) != "words" => {
                let (list, key, value) = (selected(v.list), read(v.key), read(v.value));
                if cmd == "put" {
                    self.save(&["put", &list, &key, &value])?;
                    select(self.view.items, &key);
                } else {
                    self.save(&["remove", &list, &key])?;
                }
            }
            "preview" => {
                self.tray.key_activity();
                self.undo = None;
                self.preview();
            }
            "convert" | "apply" => {
                let force = cmd == "convert";
                if self.paused || self.excluded(force) {
                    return Err("Обработка отключена".into());
                }
                let input = read(v.sample);
                let (out, _) = actions::preview(&self.cfg, &input, &self.layout, force);
                if input != out {
                    self.undo = Some((out.clone(), input));
                    quiet(|| write(v.sample, &out));
                    set(v.result, "Готово · Можно отменить");
                    let _ = tray::play(&self.cfg, if force { "convert" } else { "auto" });
                } else {
                    self.preview();
                }
            }
            "undo" => {
                if let Some((out, input)) = self.undo.take()
                    && read(v.sample) == out
                {
                    write(v.sample, &input);
                    let _ = tray::play(&self.cfg, "undo");
                } else {
                    return Err("Нет исправления для отмены".into());
                }
            }
            "query" => self.query(),
            "suggestion" => {
                if let Some(s) = actions::suggestions(&read(v.query)).first() {
                    write(v.query, s);
                }
            }
            "clear" => write(v.query, ""),
            _ if cmd.starts_with("submit/") => {
                if self.quitting
                    || self.paused
                    || self
                        .cfg
                        .lists
                        .get("search-exceptions")
                        .and_then(|m| m.get("layout-switcher"))
                        .is_some_and(|v| v == "all")
                    || self.excluded(true)
                {
                    return Err("Поиск отключён".into());
                }
                let q = read(v.query);
                let site = self.cfg.get("search-site").to_owned();
                if site != v.field("search-site") {
                    return Err("Подтвердите сайт галочкой рядом с полем.".into());
                }
                if cmd != confirmed_command(&q, &site, self.cfg.get("search-engine"))
                    || Config::load()? != self.cfg
                {
                    return Err("Данные изменились. Проверьте запрос и повторите отправку.".into());
                }
                actions::search_text(&q, &site)?;
                // The window can stay mapped while another application takes focus
                // between the GTK click and this turn of the command queue.
                if !search_focused(v.query) {
                    return Err(
                        "Поиск потерял фокус. Проверьте запрос и повторите отправку.".into(),
                    );
                }
                let cfg = self.cfg.clone();
                self.worker(move || actions::search(&cfg, &q, &site))?;
            }
            "reset-search" => {
                for key in [
                    "search-site",
                    "search-engine",
                    "search-typing",
                    "search-double-click",
                ] {
                    self.save(&["reset", key])?;
                }
                self.view.populate(&self.cfg, None);
                self.query();
            }
            "updates" => {
                v.message("Проверяем данные APT…");
                let cfg = self.cfg.clone();
                self.worker(move || actions::updates(&cfg))?;
                self.schedule.started(Instant::now());
            }
            "export" | "import" => {
                let file = read(v.file);
                if !std::path::Path::new(&file).is_absolute() {
                    return Err("Укажите полный путь к файлу.".into());
                }
                if cmd == "import" && self.pending_import.take().as_ref() != Some(&file) {
                    self.pending_import = Some(file);
                    return Err("Повторите импорт, чтобы заменить настройки и списки.".into());
                }
                self.save(&[cmd, &file])?;
            }
            _ => {
                if let Some((op, key)) = cmd.split_once('/') {
                    match op {
                        "page" => v.navigate(key),
                        "set" => self.save(&["set", key, &v.field(key)])?,
                        "reset" => {
                            self.save(&["reset", key])?;
                            self.view.populate(&self.cfg, None);
                        }
                        "play" => {
                            let field = format!("sound-{key}");
                            if self.cfg.get(&field) != v.field(&field) {
                                return Err("Сначала примените значение галочкой или Enter.".into());
                            }
                            if self.cfg.get(&field) == "off" {
                                return Err("Сигнал для этого события отключён.".into());
                            }
                            let cfg = self.cfg.clone();
                            let event = key.to_owned();
                            self.worker(move || {
                                tray::preview_cli(&cfg, &event)?;
                                Ok("Сигнал воспроизведён.".into())
                            })?;
                            self.view.message("Воспроизведение сигнала…");
                        }
                        _ => {}
                    }
                }
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn daily_updates_respect_consent_and_the_running_worker() {
        let start = Instant::now();
        let mut schedule = UpdateSchedule::default();
        assert!(!schedule.due(start, false, false));
        assert!(schedule.due(start, true, false));
        schedule.started(start);
        let tomorrow = start + Duration::from_secs(24 * 60 * 60);
        assert!(!schedule.due(tomorrow - Duration::from_secs(1), true, false));
        assert!(!schedule.due(tomorrow, false, false));
        assert!(!schedule.due(tomorrow, true, true));
        assert!(schedule.due(tomorrow, true, false));
        schedule.started(tomorrow);
        assert!(!schedule.due(tomorrow, true, false));
    }
}
