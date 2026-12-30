# RЯ Switch для Windows и macOS

Общий [модуль Rust](../src/actions/preview/keyboard.rs) сопоставляет физические клавиши. Он используется в Linux и в двух экспериментальных приложениях. Вставьте текст слева, выберите раскладки и нажмите **EN → RU** или **RU → EN**. Справа появится результат. Кнопка **«Копировать»** записывает его в буфер обмена.

| Ввод | Кнопка | Результат |
| --- | --- | --- |
| `Ghbdtn? vbh!` | EN → RU, US и русская ПК | `Привет, мир!` |
| `кгые` | RU → EN | `rust` |
| `щзутсщву вуузыуул` | RU → EN | `opencode deepseek` |

Направление задаёт пользователь. Преобразование затрагивает весь текст, включая пунктуацию. Эмодзи и символы за пределами выбранной раскладки сохраняются. Оба приложения работают внутри своего окна. В них пока нет системного автопереключения, словаря, фоновой обработки и горячих клавиш для других программ.

## Windows x86-64

Для сборки нужны Rust 1.89+ с rustup, Python 3 и 64-разрядный MinGW-w64 с GCC и windres. Команды PowerShell выполняются из корня проекта.

```powershell
rustup target add x86_64-pc-windows-gnu
python ports/windows/build.py target/windows
& .\target\windows\check.exe
$test = Start-Process .\target\windows\rya-switch.exe -ArgumentList '--self-test' -Wait -PassThru
if ($test.ExitCode -ne 0) { throw "Win32 test failed ($($test.ExitCode))" }
& .\target\windows\rya-switch.exe
```

[Сборщик](../ports/windows/build.py) работает и в Linux с кросс-компилятором MinGW-w64. Пути к инструментам можно указать через `CC` и `WINDRES`. Для запуска нужен только `rya-switch.exe`. Тест `check.exe` проверяет границы буфера и UTF-16. Параметр `--self-test` создаёт скрытое окно, вводит контрольные строки в стандартное поле Win32, нажимает кнопки и сверяет результат, сохраняя исходный текст.

Обе проверки пройдены в Windows 10 Home x64 в виртуальной машине. Визуальная оценка окна и работа с системным буфером обмена в эти тесты не входят. Экспериментальная сборка без цифровой подписи.

## macOS 13 и новее

Библиотека Rust собрана для Apple Silicon и Intel. Запуск графического интерфейса на Mac пока не проверен.

Нужны Mac, Rust 1.89+ и инструменты командной строки Xcode. Скрипт собирает приложение для архитектуры текущего Mac, формирует значок из PNG проекта и ставит локальную подпись ad hoc. Используйте пустую папку для результата.

```bash
bash ports/macos/build.sh target/macos
"target/macos/RЯ Switch.app/Contents/MacOS/RЯ Switch" --self-test
open "target/macos/RЯ Switch.app"
```

[Приложение SwiftUI](../ports/macos/RyaSwitch.swift) по умолчанию использует русскую раскладку Mac и английскую US. В окне доступны **⌘Enter** для EN → RU, **⇧⌘Enter** для RU → EN и **⇧⌘C** для копирования результата. Параметр `--self-test` проверяет вызов Rust из Swift без открытия окна.

## Проверки

[История сборок Windows и macOS](https://github.com/Foxkovsky/rya-switch/actions/workflows/ports.yml) показывает результаты для каждого изменения. Сборки из этой проверки не публикуются в [GitHub Releases](https://github.com/Foxkovsky/rya-switch/releases).

Тесты таблиц клавиш можно выполнить отдельно, без GTK и IBus.

```bash
mkdir -p target
rustc --edition 2024 --test ports/lib.rs -o target/keys
./target/keys
```
