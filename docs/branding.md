# Значок RЯ Switch

[Главная](../README.md) · [Установка](install.md) · [Исходный SVG](../assets/icons/hicolor/scalable/apps/layout-switcher.svg)

В меню и заголовке окна отображается **RЯ Switch**. Для файла меню, значков hicolor, класса окна X11 и идентификатора Wayland сохранено техническое имя `layout-switcher`. В заголовке окна логотип занимает 32 пикселя, в разделе «Профиль» — 48. Для запуска из исходников и из распакованного архива PNG встроены в программу.

| Mint-Y · EN | Mint-Y-Dark · RU |
| --- | --- |
| ![Светлая тема](screenshots/rya-overview-light.png) | ![Тёмная тема](screenshots/rya-overview-dark.png) |
| [Настройки](screenshots/rya-settings-light.png) · [Профиль](screenshots/brand-profile-light.png) · [Панель](screenshots/brand-panel-light.png) | [Настройки](screenshots/rya-settings-dark.png) · [Профиль](screenshots/brand-profile-dark.png) · [Панель](screenshots/brand-panel-dark.png) |

Снимки профиля, панели и системного меню ниже сделаны до переименования. Композиция значка и обозначения состояний сохранились.

## Как читать трей

| Обозначение | Состояние |
| --- | --- |
| Выделена R, стрелка влево | Английская раскладка |
| Выделена Я, стрелка вправо | Русская раскладка |
| Две вертикальные полоски вместо яркой стрелки | Пауза |
| Приглушённая стрелка или короткая черта | Автоматическое исправление включено или выключено |
| Черта по центру вместо букв | Активная раскладка неизвестна |

В режиме флагов видны Россия, США или Великобритания. Под флагом звёздочка обозначает автоисправление, черта — ручной режим, две полоски — паузу. Подсказка дублирует состояние текстом. В протоколе StatusNotifierItem значок передаётся в шести размерах, чтобы панель могла выбрать подходящий. В XEmbed старые панели могут сглаживать изображение при масштабировании.

![Растры трея из приложения на светлой и тёмной подложках](screenshots/brand-tray.png)

## Меню и панель Cinnamon

Снимки сделаны в изолированном Cinnamon Wayland на Linux Mint 27. Внизу слева виден постоянный значок панели задач, справа — изменяемый значок трея.

[![Меню приложений и панель Mint-Y](screenshots/brand-menu-light.png)](screenshots/brand-menu-dark.png)

[Меню с тёмным оформлением окна](screenshots/brand-menu-dark.png) · [Переключение окон по Alt+Tab](screenshots/brand-switcher.png)

## Подготовка ресурсов

[Исходник](../assets/icons/hicolor/scalable/apps/layout-switcher.svg) хранится в проекте без изменений. [Скрипт](../tools/render-icons.py) рендерит каждый размер напрямую из SVG и обновляет логотип в [обложке](../assets/cover.svg). Для GitHub векторная графика встроена в обложку без внешних ссылок. Сравнение ниже показывает исходные размеры при открытии файла в масштабе 100 %.

![Девять PNG с прозрачными углами](screenshots/brand-sizes.png)

Для пересборки ресурсов нужны Python 3 и Inkscape. Обычная сборка Rust использует готовые файлы. Выполните из корня проекта

```bash
python3 -B tools/render-icons.py
python3 -B tools/render-icons.py --check
cargo test --locked
cargo run --locked -- show
```

`--check` сверяет байты без записи. Версия Inkscape и её библиотек может влиять на кодирование PNG. `tools/check-brand.py` проверяет значки окна X11, идентификатор приложения Wayland и снимки заголовка в двух темах. Нужен изолированный стенд agent-workspace-linux с Cinnamon, Python Xlib и Pillow.

```bash
python3 -B tools/check-brand.py target/debug/layout-switcher --out .agent/out/brand
```
