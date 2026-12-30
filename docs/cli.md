# RЯ Switch в терминале Linux

Установленная команда сохраняет имя `layout-switcher` для совместимости со скриптами и пакетами предыдущих версий. После [установки](install.md) можно сразу перейти к проверке IBus.

**Сборка из исходников.** Нужны Rust 1.89 или новее, Cargo, компоновщик, GTK 3 с GDK X11, GLib, GIO, GdkPixbuf, X11 и `libsodium.so.23`. Для распознавания установите `libhunspell-1.7-0`, `hunspell-ru` и `hunspell-en-us`. [Остальные зависимости](install.md#зависимости) зависят от окружения и выбранных функций. Команды выполняются из корня проекта.

```bash
cargo build --release --locked
export PATH="$PWD/target/release:$PATH"
layout-switcher show
```

**Проба в обычном окне.** Убедитесь, что IBus работает и доступны раскладки EN и RU. В чистом профиле системный ввод выключен.

```bash
layout-switcher start
layout-switcher set system-input true
layout-switcher status
```

Дождитесь «IBus подключён» и проверьте слово в пустом документе. Если поле обходит IBus, автоматического исправления в нём не будет. Отключить режим можно командой `layout-switcher set system-input false`. Завершение процесса возвращает прежний метод ввода, если вы не выбрали другой вручную. В обычном профиле значение настройки сохраняется для следующего запуска.

**Проба в отдельном редакторе.** На странице «Обзор» введите `ghbdtn` и нажмите Enter. Проверьте результат `привет` и кнопку «Отменить». Убедитесь, что в системе есть русская и английская раскладки. В разделе «Правила и клавиши» нажмите «Добавить сочетания», затем вернитесь в «Обзор» и нажмите **«Открыть Xed»**. Обе команды доступны и из терминала.

```bash
layout-switcher shortcuts
layout-switcher run -- xed --standalone
```

В EN наберите `ghbdtn` и пробел, затем нажмите клавиши V, B, H. Должно получиться `привет мир`. Обычный запуск Xed не подключает модуль. Храните `layout-switcher` и `liblayout_switcher.so` в одной папке. Файл [для меню приложений](../data/layout-switcher.desktop) предполагает, что команда `layout-switcher` доступна в `PATH` графического сеанса.

| Что сделать | Команда |
| --- | --- |
| Проверить состояние | `layout-switcher status` |
| Узнать тип сеанса и активную раскладку | `layout-switcher doctor` |
| Открыть настройки | `layout-switcher settings` |
| Приостановить или продолжить | `layout-switcher pause` · `layout-switcher resume` |
| Открыть локальную строку поиска | `layout-switcher search` |
| Посмотреть справку | `layout-switcher --help` |
| Завершить работу | `layout-switcher stop` |

## Обработка текста

Проверка слова по словарю и ручное преобразование физической раскладки выполняются через стандартный ввод.

```bash
printf 'ghbdtn\n' | layout-switcher check EN
printf 'руддщ\n' | layout-switcher convert RU
```

## Подключить приложение

| Программа | Как начать | Область действия |
| --- | --- | --- |
| [Xed](guide.md) | Кнопка «Открыть Xed» или `layout-switcher run -- xed --standalone` | Документ GTK 3 в новом процессе |
| [Firefox](firefox.md) | `layout-switcher start`, затем `layout-switcher firefox prepare` и временная загрузка расширения | Alt+Shift+Y в многострочном поле до потери фокуса |
| [LibreOffice Writer](writer.md) | `layout-switcher open writer Пример.odt` | Обычный текст открытого таким способом документа |
| [VS Code](code.md) | `layout-switcher open code Пример.txt` | Локальные вкладки Plain Text в отдельном профиле |
| [Velocitty](terminal.md) | `layout-switcher open velocitty` | Первое слово в отдельном Bash без истории |

В Writer и VS Code укажите существующий файл. Для ручной замены слова или выделения в этих редакторах и Firefox используйте **Ctrl+Alt+Shift+J**, для немедленной отмены — **Ctrl+Alt+Shift+K**. В Xed сначала выполните `layout-switcher shortcuts`. В терминале доступны [отдельные команды Readline](terminal.md#управление).


## Личный словарь и дневник

Добавьте слово в правильной раскладке командой `layout-switcher learn zig`. Для просмотра включённого дневника используйте `layout-switcher diary view`.
