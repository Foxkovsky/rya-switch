"""E03, F02, F04–F06. Real GTK input and tray protocol on a private AWL X11 desktop.
python3 -B tools/check-panel.py /absolute/path/to/layout-switcher
"""
import argparse
import ctypes
import os
from pathlib import Path
import re
import runpy
import subprocess as sp
import sys
import tempfile
import time

QA = runpy.run_path(str(Path(__file__).with_name("check-editor.py")))
need, wait, process = QA["require"], QA["wait_until"], QA["process"]
TITLE = "RЯ Switch"
WATCHER = "org.kde.StatusNotifierWatcher"
NOTIFY = "org.freedesktop.Notifications"
EDIT = "Panel fixture"
MESSAGES = ["Проверка ввода приостановлена", "Проверка ввода возобновлена",
            "Раскладка исправлена", "Не удалось прочитать профиль. Сохранены последние рабочие значения."]


def xkb_group():
    x = ctypes.CDLL("libX11.so.6")
    x.XOpenDisplay.restype = ctypes.c_void_p
    display = ctypes.c_void_p(x.XOpenDisplay(None))
    need(display.value, "Нет дисплея Xvfb")
    try:
        state = ctypes.create_string_buffer(64)
        need(x.XkbGetState(display, 256, state) == 0, "Ошибка чтения группы XKB")
        return state.raw[0]
    finally:
        x.XCloseDisplay(display)


def fixture(workspace):
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk
    need(os.environ.get("LAYOUT_SWITCHER_PID") == str(os.getpid())
         and os.environ.get("AGENT_WORKSPACE_ID") == workspace, "Подключение модуля")
    win = Gtk.Window(title=EDIT)
    win.set_default_size(420, 200)
    view = Gtk.TextView()
    view.set_left_margin(20)
    view.set_top_margin(20)
    win.add(view)
    buf = view.get_buffer()
    win.show_all()
    view.grab_focus()
    win.present()

    def control(*_):
        line = sys.stdin.readline().strip()
        if not line:
            Gtk.main_quit()
            return False
        if line in ("readonly", "writable", "blank", "empty"):
            view.set_editable(line in ("writable", "blank"))
            buf.set_text("" if line in ("blank", "empty") else "orchard   violet")
            buf.place_cursor(buf.get_end_iter())
        bounds = buf.get_selection_bounds()
        selected = buf.get_text(*bounds, True) if bounds else ""
        value = buf.get_text(*buf.get_bounds(), True)
        result = {
            "selected": selected == "orchard",
            "corrected": value == "привет ",
            "intact": value == "orchard   violet",
            "typed": value == "orchard   violetz",
            "focused": view.has_focus() and win.is_active(),
        }
        print(int(result.get(line, True)), flush=True)
        return True

    GLib.io_add_watch(sys.stdin, GLib.IO_IN, control)
    Gtk.main()


def observer(version):
    # Reuse the read-only GTK coordinate observer. Match only fixed labels
    # and synthetic queries in our own window, never return any text.
    helper = runpy.run_path(str(Path(__file__).with_name("check-diary-view.py")))
    fields = {"version": version, "help": "Первые шаги", "settings": "Настройки",
              "settings_row": "Запускать при входе", "reset": "Сбросить настройки поиска",
              "letter": "z", "word": "orchard", "home": "Проверка ввода",
              "sounds": "Звуки", "play": "Прослушать",
              "bad_wave": "Ожидается непустой WAV с аудиоданными PCM",
              "no_sink": "Не удалось воспроизвести сигнал. Проверьте файл и звуковое устройство.",
              "hint": "Пример     ghbdtn  →  привет"}
    table = ",".join('{"%s","%s"}' % pair for pair in fields.items())
    source = helper["OBSERVER"].replace("TABLE", table).replace("RЯ Switch · Дневник", TITLE)
    source = source.replace("extern S gtk_entry_get_placeholder_text", "extern S gtk_entry_get_text(P), gtk_entry_get_placeholder_text")
    source = source.replace("name=gtk_entry_get_placeholder_text(w);", "name=gtk_entry_get_text(w);")
    source = source.replace("name=gtk_button_get_label(w);", """
        extern char *gtk_widget_get_tooltip_text(P);
        extern void g_free(P);
        char *tip=gtk_widget_get_tooltip_text(w);
        name=tip && !strcmp(tip,"Прослушать") ? "Прослушать" : gtk_button_get_label(w);
        g_free(tip);
    """)
    path = Path.cwd() / "observe.so"
    sp.run(["cc", "-shared", "-fPIC", "-x", "c", "-", "-o", path, "-l:libgtk-3.so.0"],
           input=source, text=True, timeout=12, check=True)
    return path


def probe(binary, workspace):
    runtime = QA["ensure_desktop"](workspace)
    root = Path.cwd()
    os.environ.update(GDK_BACKEND="x11", XDG_SESSION_TYPE="x11", GSETTINGS_BACKEND="memory",
                      NO_AT_BRIDGE="1", GIO_USE_VFS="local", PULSE_SERVER=f"unix:{runtime}/none",
                      PIPEWIRE_REMOTE="missing", GTK_IM_MODULE="simple", PYTHONDONTWRITEBYTECODE="1")
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
    stub = root / "xdg-open"
    stub.write_text('#!/bin/sh\n: > "$TEST_RECEIVER"\nexit 1\n')
    stub.chmod(0o700)
    if Path("/usr/bin/bwrap").is_file():
        (root / "bwrap").symlink_to("/usr/bin/bwrap")  # GTK image loader
    receiver = root / "attempt"
    with QA["private_bus"](runtime, "session"), QA["private_bus"](runtime, "system"):
        import dbus
        import dbus.service
        from dbus.mainloop.glib import DBusGMainLoop
        from gi.repository import GLib
        DBusGMainLoop(set_as_default=True)
        bus = dbus.bus.BusConnection(os.environ["DBUS_SESSION_BUS_ADDRESS"])
        notices, registrations = [], []

        class Host(dbus.service.Object):
            @dbus.service.method(WATCHER, in_signature="s", sender_keyword="sender")
            def RegisterStatusNotifierItem(self, path, sender=None):
                registrations.append((str(sender), str(path)))

            @dbus.service.method(NOTIFY, in_signature="susssasa{sv}i", out_signature="u")
            def Notify(self, app, ident, icon, summary, body, actions, hints, timeout):
                valid = (app == summary == TITLE and not ident and icon == "layout-switcher"
                         and not actions and set(hints) == {"image-data"} and timeout == 2500
                         and len(hints["image-data"][-1]) == 48 * 48 * 4 and body in MESSAGES)
                notices.append(MESSAGES.index(body) if valid else -1)
                return len(notices)

        watcher = dbus.service.BusName(WATCHER, bus=bus, do_not_queue=True)
        notifier = dbus.service.BusName(NOTIFY, bus=bus, do_not_queue=True)
        tray = Host(watcher, "/StatusNotifierWatcher")
        sink = Host(notifier, "/org/freedesktop/Notifications")
        context = GLib.MainContext.default()

        def pump(delay=.12):
            end = time.monotonic() + delay
            while time.monotonic() < end:
                while context.pending():
                    context.iteration(False)
                time.sleep(.005)

        def cli(*args):
            return sp.check_output([binary, *args], text=True, timeout=4).strip()

        need(cli("status") == "Остановлен", "Профиль занят")
        env = dict(os.environ, GTK_MODULES=str(observer(cli("--version"))),
                   TEST_RECEIVER=str(receiver), PATH=str(root))
        # -D leaves the checked program as our direct child. Do not record
        # payloads, only socket families and connection addresses.
        trace = root / "connections"
        command = ["/usr/bin/strace", "-D", "-qq", "-f", "-s", "0", "-e", "trace=connect,socket",
                   "-o", trace, binary, "--serve"]
        with process(command, env=env, stdout=sp.PIPE) as app:
            os.set_blocking(app.stdout.fileno(), False)
            wait(lambda: (pump(.04) or registrations), "SNI")
            owner, path = registrations[0]
            need(QA["bus_call"]("session", "org.freedesktop.DBus", "/org/freedesktop/DBus",
                                "GetConnectionUnixProcessID", "s", owner) == app.pid
                 and path == "/StatusNotifierItem", "Чужой SNI")
            menu = dbus.Interface(bus.get_object(owner, "/Menu", introspect=False), "com.canonical.dbusmenu")
            wait(lambda: "трей есть" in cli("status"), "Регистрация меню")
            state = {}

            def active(pid, title):
                need(os.environ["AGENT_WORKSPACE_ID"] == workspace and
                     (runtime / "control.sock").is_socket(), "Рабочий стол")
                xid = sp.run(["xdotool", "getactivewindow"], text=True, capture_output=True).stdout.strip()
                if not xid.isdigit():
                    return False
                props = sp.run(["xprop", "-id", xid, "_NET_WM_PID", "_NET_WM_NAME"],
                               text=True, capture_output=True).stdout
                return f" = {pid}\n" in props and f'"{title}"' in props

            def page(key, visible=True):
                def mapped():
                    nonlocal state
                    for line in app.stdout.readlines():
                        if line.endswith(b"\n"):
                            state = {item.split(":")[0]: item.split(":")[1:3]
                                     for item in reversed(line.decode().split())}  # first matching button
                    return active(app.pid, TITLE) and (key in state) == visible
                try:
                    wait(mapped, "Экран " + key)
                except RuntimeError as err:
                    raise RuntimeError(f"{err}, контролы {state}") from err

            def click(key):
                page(key)
                need(active(app.pid, TITLE), "Фокус кнопки " + key)
                sp.run(["xdotool", "mousemove", *state[key], "click", "1"], timeout=3, check=True)

            def menu_click(label, target=None):
                need(app.poll() is None, "Служба остановлена")
                _, (_, _, children) = menu.GetLayout(0, -1, [], signature="iias", timeout=3)
                ids = [idx for idx, props, _ in children if props["label"] == label
                       and props["visible"] and props["enabled"]]
                need(len(ids) == 1, "Пункт меню " + label)
                menu.Event(ids[0], "clicked", dbus.Int32(0, variant_level=1), 0,
                           signature="isvu", timeout=3)
                pump(.25)
                if target:
                    page(target)

            def close():
                need(active(app.pid, TITLE), "Нет фокуса RЯ Switch")
                sp.run(["xdotool", "key", "alt+F4"], timeout=3, check=True)
                wait(lambda: "окно скрыто" in cli("status"), "Скрытие окна")
                need(f"PID {app.pid}" in cli("status"), "Смена процесса")

            item = dbus.Interface(bus.get_object(owner, path, introspect=False),
                                  "org.freedesktop.DBus.Properties")

            def icon(lang="EN", auto=True, paused=False):
                run = "Пауза" if paused else "Работает"
                mode = "вкл" if auto else "выкл"
                title = f"{TITLE} · {lang} · {run} · Автоисправление {mode}."
                def prop(name):
                    return item.Get("org.kde.StatusNotifierItem", name, timeout=3, byte_arrays=True)
                wait(lambda: prop("Title") == title, "Подпись " + title)
                need(prop("ToolTip")[-1] == title and prop("Status") == "Active", "Подсказка значка")
                need(xkb_group() == int(lang == "RU"), "Раскладка XKB")
                need(f"{run} · {lang} · авто {mode}" in cli("status")
                     and cli("get", "auto") == str(auto).lower(), "Сверка меню, службы и CLI")
                pixels = prop("IconPixmap")
                need(pixels and all(w == h and len(raw) == w * h * 4 for w, h, raw in pixels), "Значок")
                return tuple(bytes(raw) for _, _, raw in pixels)

            normal = icon()
            bad = sp.run([binary, "set", "auto", "maybe"], capture_output=True, timeout=3)
            need(bad.returncode != 0 and icon() == normal, "Неверная настройка изменила состояние трея")
            menu_click("Сменить раскладку")
            need(icon("RU") != normal, "Нет смены значка EN → RU")
            menu_click("Сменить раскладку")
            need(icon() == normal, "Нет возврата EN")
            menu_click("Отключить автоисправление")
            need(icon(auto=False) != normal, "Значок выключенной автоматики")
            menu_click("Включить автоисправление")
            need(icon() == normal, "Нет возврата автоматики")
            menu_click("Справка", "help")
            close()
            menu_click("О программе", "version")
            close()
            menu_click("Включить звуки")
            need(cli("get", "sounds") == "true", "Включение звука из меню")
            menu_click("Выключить звуки")
            need(cli("get", "sounds") == "false", "Выключение звука из меню")
            menu_click("Открыть RЯ Switch", "home")
            page("hint")
            cli("set", "hints", "false")
            cli("status")
            page("hint", False)
            broken = root / "bad.wav"
            broken.write_bytes(b"RIFF")
            cli("set", "sound-auto", broken)
            cli("status")
            click("sounds")
            pump(.5)  # let GTK finish arranging the scrollable sound controls
            click("play")
            page("bad_wave")
            cli("reset", "sound-auto")
            cli("status")
            click("play")
            page("no_sink")
            print("F05 · Кнопка прослушивания, ошибки файла и устройства в окне", flush=True)
            close()
            menu_click("Приостановить")
            need(icon(paused=True) != normal, "Значок паузы")
            menu_click("Возобновить")
            need(icon() == normal, "Нет возврата из паузы")
            pump(.3)
            need(notices == [0, 1], "Пауза и возобновление")
            with process([binary, "run", "--", "/usr/bin/python3", "-B", Path(__file__).resolve(),
                          binary, "--workspace", workspace, "--fixture"], stdin=sp.PIPE,
                         stdout=sp.PIPE, text=True) as editor:
                def test(name):
                    editor.stdin.write(name + "\n")
                    editor.stdin.flush()
                    return editor.stdout.readline().strip() == "1"

                def focused():
                    return active(editor.pid, EDIT) and test("focused")

                def input_event(*args):
                    wait(focused, "Фокус тестового редактора")
                    sp.run(["xdotool", *args], check=True, timeout=4)
                    pump(.23)

                def double(word=True):
                    wait(focused, "Поле для двойного щелчка")
                    input_event("mousemove", "--window", sp.check_output(
                        ["xdotool", "getactivewindow"], text=True).strip(), "40", "28",
                        "click", "--repeat", "2", "--delay", "65", "1")
                    need(test("selected") == word, "Обычное выделение слова")
                    pump(.32)

                wait(focused, "Редактор")
                test("readonly")
                for enabled in (False, True):
                    if enabled:
                        cli("set", "search-typing", "true")
                    input_event("key", "z")
                    if enabled:
                        page("letter")
                        close()
                    else:
                        need(focused(), "Поиск включён без согласия")
                    double()
                    need(focused(), "Независимость двойного щелчка")
                cli("set", "search-double-click", "true")
                cli("set", "search-typing", "false")
                input_event("key", "z")
                need(focused(), "Поиск по набору не выключен")
                double()
                page("word")
                close()
                test("empty")
                double(False)
                need(focused(), "Открыт поиск без слова")
                cli("set", "search-typing", "true")
                test("writable")
                input_event("key", "z")
                need(focused() and test("typed"), "Ввод в редактируемое поле")
                double()
                need(focused(), "Двойной щелчок в редакторе")
                test("readonly")
                for mode, key in (("auto", "python3"), ("all", "title:" + EDIT)):
                    cli("put", "search-exceptions", key, mode)
                    input_event("key", "z")
                    double()
                    need(focused() and test("intact"), "Исключение поиска")
                    if mode == "auto":
                        cli("remove", "search-exceptions", key)
                cli("set", "search-site", "example.org")
                cli("set", "search-engine", "duckduckgo")
                menu_click("Поиск…", "reset")
                click("reset")
                wait(lambda: cli("get", "search-typing") == "false" and
                     cli("get", "search-double-click") == "false", "Сброс поиска")
                need(cli("get", "search-site") == "" and cli("get", "search-engine") == "yandex"
                     and "title:" + EDIT in cli("list", "search-exceptions"), "Сохранность исключений")
                close()
                cli("remove", "search-exceptions", "title:" + EDIT)
                input_event("key", "z")
                double()
                need(focused() and test("intact") and not receiver.exists(), "Лишняя передача")
                print("E03 · два способа открытия, выделение, обычное поле, исключения и сброс. 0 передач", flush=True)
                def correction():
                    if xkb_group() == 1:
                        menu_click("Сменить раскладку")
                    wait(lambda: xkb_group() == 0, "Раскладка EN перед исправлением")
                    test("blank")
                    input_event("type", "--delay", "65", "ghbdtn ")
                    wait(lambda: test("corrected") and xkb_group() == 1, "Исправление и переход на RU")
                    pump(.35)

                correction()
                need(notices == [0, 1], "Лишнее уведомление об исправлении по умолчанию")
                menu_click("Настройки…", "settings_row")
                close()
                print("F06 · меню SNI, справка, версия, скрытие, повторный ввод и настройки", flush=True)
                profile = Path(os.environ["XDG_CONFIG_HOME"]) / "layout-switcher/config.json"
                saved = profile.read_bytes()
                profile.write_bytes(b"{")
                pump(.7)
                profile.write_bytes(saved)
                cli("status")
                need(notices == [0, 1, 3], "Профиль или неожиданные данные уведомления")
                cli("set", "notify-corrections", "true")
                correction()
                need(notices == [0, 1, 3, 2], "Уведомление об исправлении")
                cli("set", "notifications", "false")
                correction()
                cli("set", "hints", "true")
                cli("pause")
                cli("resume")
                pump(.4)
                menu_click("Открыть RЯ Switch", "hint")
                close()
                need(notices == [0, 1, 3, 2], "Отключение уведомлений")
                cli("set", "notifications", "true")
                cli("status")
                sink.remove_from_connection()
                bus.release_name(NOTIFY)
                cli("pause")
                cli("resume")
                pump(.3)
                need(focused() and "Работает" in cli("status"), "Отказ получателя")
                print("F04 · подсказки, четыре фиксированных сообщения, отключение и отказ D-Bus")
            menu_click("Выход")
            need(app.wait(timeout=5) == 0 and not receiver.exists(), "Остановка")
            need(cli("status") == "Остановлен", "Служба работает после выхода")
            print("F02 · SNI, значки, подсказки, XKB EN → RU → EN, автоматика, звук, пауза и выход")
        tray.remove_from_connection()
        bus.close()
        need(not re.search(r"\bAF_INET6?\b", trace.read_text()), "Обнаружена IP-сеть")
        print("Служба и её дочерние процессы · 0 сокетов и подключений IPv4/IPv6")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--fixture", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    if args.fixture:
        fixture(args.workspace)
    elif args.workspace:
        probe(binary, args.workspace)
    else:
        with tempfile.TemporaryDirectory(prefix="layout-panel-") as tmp:
            QA["isolated"](Path(tmp).resolve(), binary, False, script=__file__, timeout=80)
