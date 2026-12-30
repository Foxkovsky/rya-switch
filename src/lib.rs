//! Linux desktop controller. GTK is initialised only in the graphical process.
mod actions;
mod brand;
mod bridge;
mod cinnamon;
mod clients;
mod config;
mod desktop;
mod editor;
mod filters;
mod gtk;
mod ipc;
mod records;
mod system_input;
mod transform;
mod tray;

use config::Config;
use std::io;
use std::process::{Command, ExitCode};

const HELP: &str = r#"RЯ Switch · RU ↔ EN

  layout-switcher [show | settings | search]    Открыть окно, настройки или поиск
  layout-switcher share                       Поделиться публичной ссылкой через почтовую программу
  layout-switcher start | status | pause | resume | stop
  layout-switcher start --headless             В графической сессии без окна и трея
  layout-switcher doctor                       Диагностика профиля и сессии
  layout-switcher case invert|upper|lower      Изменить регистр
  layout-switcher translit EN|RU               Латиница → кириллица или обратно
  layout-switcher shell bash                   Привязка для интерактивного Bash
  layout-switcher words                        Числа или суммы прописью
  layout-switcher decide EN|RU|--batch         Решение и конечная раскладка в JSON
  layout-switcher run -- ПРОГРАММА [АРГУМЕНТЫ]   Подключить редактор GTK 3
  layout-switcher open writer ФАЙЛ.odt | open code ФАЙЛ.txt
  layout-switcher open velocitty               Новое окно с отдельным Bash
  layout-switcher firefox prepare | firefox remove   Подключение расширения Firefox
  layout-switcher convert [EN|RU]              Преобразовать текст из stdin
  layout-switcher check [EN|RU]                Проверить слово из stdin
  layout-switcher config                       Сводка без пользовательских строк
  layout-switcher keys                         Имена параметров и списков
  layout-switcher learn СЛОВО                  Запомнить правильное написание для проверки раскладки
  layout-switcher shortcuts                    Добавить недостающие сочетания
  layout-switcher get КЛЮЧ | set КЛЮЧ ЗНАЧЕНИЕ | reset КЛЮЧ
  layout-switcher list СПИСОК | put СПИСОК КЛЮЧ ЗНАЧЕНИЕ | remove СПИСОК КЛЮЧ
  layout-switcher export ФАЙЛ | import ФАЙЛ     Перенести профиль
  layout-switcher diary|history status|enable|disable|clear|add
  layout-switcher diary view                    Открыть просмотр дневника
  layout-switcher diary delete ДАТА [ДАТА] --confirm  Удалить период по UTC
  layout-switcher diary reset --confirm         Удалить записи и защиту дневника без восстановления
  layout-switcher history get НОМЕР             Вывести выбранную запись, 1 — последняя
  layout-switcher diary password|unprotect      Пароль через stdin, при смене сначала старый
  layout-switcher diary get НОМЕР | list [ДАТА [ДАТА]] [--oldest]
  layout-switcher diary find [ДАТА [ДАТА]] [--case] [--word] [--oldest]   Запрос через stdin
  layout-switcher diary rtf НОВЫЙ_ФАЙЛ [ДАТА [ДАТА]]   Открытый текст, даты ГГГГ-ММ-ДД по UTC
  layout-switcher diary export|import ФАЙЛ       Пароль через stdin
  layout-switcher updates                      Проверить доступную версию в APT
  layout-switcher sound СОБЫТИЕ                Прослушать назначенный сигнал
  layout-switcher --help | --version

Действия hotkeys
  convert, undo, case, translit, words, switch, expand, pause, search,
  accept-rule, reject-rule, copy-convert, copy-translit, paste-plain,
  maximize, minimize, history-add, history-pick, diary-add, diary-clipboard,
  convert-word, convert-selection, show, settings, diary-view, toggle-auto,
  toggle-sound, expansion-add, expansion-pick
Сброс всех назначений    layout-switcher reset hotkeys
Системный ввод    layout-switcher set system-input true
  Для совместимых полей IBus. Отключение — set system-input false.
  Ctrl+Alt+J исправляет последнее слово, Ctrl+Alt+U отменяет исправление.
Пример    layout-switcher put hotkeys convert '<Control>j'
Команда shortcuts добавляет сочетания Ctrl+Alt+Shift с J для convert, K для undo и L для switch.
Уже назначенные команды сохраняют свои клавиши. При конфликте с другим
назначением или известным сочетанием Cinnamon изменения не записываются.

Логические значения — true и false. Изменения применяются сразу.
Пример    layout-switcher put exceptions xed all
Коды      0 успех, 1 ошибка операции, 2 ошибка команды, 3 нет доступной сессии."#;

pub fn run() -> ExitCode {
    let args: Result<Vec<String>, _> = std::env::args_os()
        .skip(1)
        .map(|s| s.into_string())
        .collect();
    let Ok(args) = args else {
        eprintln!("Ожидаются аргументы в UTF-8");
        return 2.into();
    };
    let cmd = args.first().map_or("show", String::as_str);
    let params = args.get(1..).unwrap_or_default();
    let mut error_code = 1;
    let result = (|| -> Result<String, String> {
        match (cmd, params) {
            ("--help" | "-h" | "help", []) => Ok(HELP.into()),
            ("--version" | "-V", []) => Ok(format!("RЯ Switch {}", env!("CARGO_PKG_VERSION"))),
            ("diary", [action]) if action == "view" => {
                error_code = 3;
                ipc::start("diary-view")
            }
            ("history" | "diary", _) => records::command(&args),
            ("keys", []) => Ok(config::options()
                .iter()
                .map(|(k, n, t)| format!("{k}\t{t}\t{n}"))
                .chain(config::LISTS.iter().map(|(k, n)| format!("{k}\tlist\t{n}")))
                .collect::<Vec<_>>()
                .join("\n")),
            ("shortcuts", [])
            | (
                "config" | "get" | "set" | "reset" | "list" | "put" | "remove" | "export"
                | "import" | "learn",
                _,
            ) => config::command(&args),
            ("shell", [shell]) if shell == "bash" => Ok(include_str!("readline.bash").into()),
            ("open", [app, rest @ ..]) => clients::open(app, rest),
            ("firefox", [action]) => clients::firefox(action),
            (path, [addon]) if clients::native(path, addon) => clients::reply(),
            ("bridge", [app, action]) => bridge::command(app, action),
            ("--readline", []) => filters::readline(),
            ("doctor", []) => ipc::doctor(),
            ("start", [flag]) if flag == "--headless" => {
                error_code = 3;
                ipc::start("headless")
            }
            ("--serve-headless", []) => {
                error_code = 3;
                ipc::headless().map(|_| String::new())
            }
            ("case", [mode]) if matches!(mode.as_str(), "upper" | "lower" | "invert") => {
                filters::filter(cmd, mode)
            }
            ("words", []) => filters::filter(cmd, ""),
            ("check" | "convert", []) => filters::filter(cmd, "EN"),
            ("check" | "convert" | "translit" | "decide", [lang])
                if matches!(lang.as_str(), "RU" | "EN")
                    || (cmd == "decide" && lang == "--batch") =>
            {
                filters::filter(cmd, lang)
            }
            ("updates", []) => actions::updates(&Config::load()?),
            ("sound", [event]) => tray::preview_cli(&Config::load()?, event).map(|_| String::new()),
            ("run", [sep, prog, rest @ ..]) if sep == "--" => {
                let exe = std::env::current_exe().map_err(|e| e.to_string())?;
                let plugin = exe.with_file_name("liblayout_switcher.so");
                if !plugin.is_file() {
                    return Err("Нет модуля liblayout_switcher.so рядом с программой".into());
                }
                error_code = 3;
                ipc::start("start")?;
                error_code = 1;
                let mut modules = std::env::var_os("GTK_MODULES").unwrap_or_default();
                if !modules.is_empty() {
                    modules.push(":");
                }
                modules.push(plugin);
                let mut child = Command::new(prog);
                child
                    .args(rest)
                    .env("GTK_MODULES", modules)
                    .env("LAYOUT_SWITCHER_PID", std::process::id().to_string())
                    .env(
                        "LAYOUT_SWITCHER_EDITOR",
                        std::path::Path::new(prog)
                            .file_name()
                            .ok_or("Укажите программу")?,
                    );
                use std::os::unix::process::CommandExt;
                Err(child.exec().to_string())
            }
            ("--autostart", []) if !Config::load()?.enabled("autostart") => Ok(String::new()),
            ("--serve", []) => {
                error_code = 3;
                desktop::serve().map(|_| String::new())
            }
            ("show" | "settings" | "start" | "--autostart" | "search" | "share", []) => {
                error_code = 3;
                ipc::start(if cmd == "--autostart" { "start" } else { cmd })
            }
            ("pause" | "resume" | "status" | "stop", []) => {
                error_code = 3;
                match ipc::send(cmd) {
                    Err(e) if cmd == "status" && e.kind() == io::ErrorKind::ConnectionRefused => {
                        Ok("Остановлен".to_string())
                    }
                    result => result.map_err(|e| format!("Нет ответа переключателя. {e}")),
                }
            }
            _ => {
                error_code = 2;
                Err("Неверная команда или число аргументов. См. layout-switcher --help".into())
            }
        }
    })();
    match result {
        Ok(s) => {
            if matches!(cmd, "convert" | "check" | "words" | "case" | "translit")
                || (cmd == "decide" && params[0] == "--batch")
            {
                print!("{s}")
            } else if !s.is_empty() {
                println!("{s}")
            }
            ExitCode::SUCCESS
        }
        Err(message) => {
            eprintln!("{message}");
            ExitCode::from(error_code)
        }
    }
}
