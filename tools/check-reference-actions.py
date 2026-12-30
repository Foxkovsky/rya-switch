"""Сравнить команды W5–W10, сокращения и пробелы в подключённом GtkTextView.

python3 -B tools/check-probe45.py /путь/к/layout-switcher [--cinnamon]
Исходный текст задаётся в буфере виджета. События клавиш получает только
активное поле на отдельном рабочем столе, без глобального перехвата ввода.
"""
import argparse
from contextlib import ExitStack
import ctypes
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
import time


desk = runpy.run_path(str(Path(__file__).with_name("check-editor.py")))
require = desk["require"]
PHRASE = "тестовая строка"
KEYS = dict(convert="j", case="k", translit="l", words="m", undo="u", expand="e", switch="q")


def cli(*command, data="", code=0):
    p = sp.run([args.binary, *command], input=data, capture_output=True, text=True, timeout=5)
    require(p.returncode == code, f"{command} — код {p.returncode}, ожидался {code} {p.stderr}")
    return p.stdout


def x11_source(stack):
    x = ctypes.CDLL("libX11.so.6")
    x.XOpenDisplay.restype = ctypes.c_void_p
    display = ctypes.c_void_p(x.XOpenDisplay(None))
    require(display.value, "Нет дисплея X11")
    stack.callback(x.XCloseDisplay, display)

    def source():
        state = ctypes.create_string_buffer(64)
        require(x.XkbGetState(display, 256, state) == 0, "Ошибка XkbGetState")
        return {0: "us", 1: "ru"}.get(state.raw[0])

    return source


def exercise(view, key, group):
    buf = view.get_buffer()

    def fill(text, select=False):
        buf.set_text(text)
        if select:
            buf.select_range(*buf.get_bounds())

    def check(label, expected, select=False):
        actual = buf.get_text(*buf.get_bounds(), True)
        marks = tuple(buf.get_iter_at_mark(m).get_offset()
                      for m in (buf.get_insert(), buf.get_selection_bound()))
        wanted = (0 if select else len(expected), len(expected))
        require((actual, marks) == (expected, wanted),
                f"{label} — получено {actual!r} {marks}, ожидалось {expected!r} {wanted}")
        return repr(actual)

    # The same explicitly assigned combinations as in windows-observations.md.
    for label, before, letter, after, initial, target in (
        ("W5", "her", "j", "рук", "us", "ru"),
        ("W6", "рук", "j", "her", "ru", "us"),
        ("W7", "her", "k", "HER", "us", "us"),
        ("W8", "рук", "l", "ruk", "ru", "ru"),
        ("W9", "42", "m", "Сорок два", "ru", "ru"),
        ("W10", "21-05", "m", "Двадцать один рубль 05 копеек", "ru", "ru"),
    ):
        if label == "W8":
            key("q")
        group(initial)
        fill(before, select=True)
        key(letter)
        group(target)
        result = check(label, after, select=True)
        print(f"{label} Ctrl+{letter.upper()} {before!r} {initial} → {result} {target}", flush=True)

    # Keep layout recognition separate from abbreviation and punctuation rules.
    cli("set", "auto", "false")
    for short, initial in (("тст", "ru"), ("ncn", "us")):
        if initial == "us":
            # A07 protects the word under the cursor on a manual switch.
            # Finish it using an actual key before starting the next C04
            # sample. set_text() alone would silently retain that context.
            check("C04 before switch", "тст")
            key("q")
            group("us")
            key("space")
            check("A07 after switch", "тст ")
            print("A07 Ctrl+Q сохранил прежнее сокращение и один пробел", flush=True)
        group(initial)
        for boundary, tail in (("space", " "), ("Return", "\n"), ("Tab", "\t"), ("e", "")):
            fill(short)
            key(boundary)
            group("ru")
            label = "C04 " + ("Ctrl+E" if boundary == "e" else boundary)
            result = check(label, PHRASE + tail)
            key("u")
            group(initial)
            undo = check(label + " / Ctrl+U", short + tail)
            print(f"{label} {short!r} → {result} → {undo} {initial}", flush=True)
    fill("xncn")
    key("space")
    check("C04 часть слова", "xncn ")
    cli("set", "expand", "false")
    fill("ncn")
    key("space")
    check("C04 автозамены выключены", "ncn ")
    print("C04 часть слова и отключённые замены сохранены", flush=True)

    for enabled in (False, True):
        cli("set", "double-space", str(enabled).lower())
        for count in (2, 3):
            fill("раз")
            for _ in range(count):
                key("space")
            spaces = " " * count
            expected = "раз" + ("," + spaces[1:] if enabled else spaces)
            label = f"C08 double-space={enabled} пробелов={count}"
            check(label, expected)
            buf.insert_at_cursor("два")
            result = check(label + " / слово", expected + "два")
            fill("раз")
            for _ in range(count):
                key("space")
            check(label + " / до отмены", expected)
            key("u")
            # A third keystroke has moved the cursor beyond the undo target.
            after = "раз  " if enabled and count == 2 else expected
            undo = check(label + " / Ctrl+U", after)
            raw = "раз" + spaces + "два"
            stream = cli("check", "RU", data=raw)
            require(stream == ("раз, два" if enabled and count == 2 else raw),
                    f"{label} — CLI вернул {stream!r}")
            print(f"{label} GTK {result}, CLI {stream!r}, Ctrl+U до слова {undo}", flush=True)


def fixture():
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    require(args.workspace and os.environ.get("AGENT_WORKSPACE_ID") == args.workspace
            and runtime.name == args.workspace and runtime.parent.name == "agent-workspace-linux"
            and (runtime / "control.sock").is_socket() and Path.home() == Path.cwd() / "home"
            and os.environ.get("DBUS_SESSION_BUS_ADDRESS") == f"unix:path={runtime}/session.sock"
            and os.environ.get("LAYOUT_SWITCHER_PID") == str(os.getpid()),
            "Ожидается дочерний процесс тестового рабочего стола")
    if args.cinnamon:
        require("DISPLAY" not in os.environ and os.environ.get("WAYLAND_DISPLAY") == "wayland-0"
                and (runtime / "wayland-0").is_socket(), "Нужен изолированный Cinnamon Wayland")
    else:
        desk["ensure_desktop"](args.workspace)
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gtk

    display = Gdk.Display.get_default()
    backend = display.__gtype__.name
    require(backend == ("GdkWaylandDisplay" if args.cinnamon else "GdkX11Display"),
            f"Неверный дисплей {backend}")
    with ExitStack() as stack:
        source = desk["cinnamon_source"] if args.cinnamon else x11_source(stack)
        window = Gtk.Window(title="Layout Switcher · Probe 45")
        stack.callback(window.destroy)
        view = Gtk.TextView()
        window.add(view)
        window.set_default_size(520, 200)
        window.show_all()
        view.grab_focus()

        def wait(predicate, label):
            limit = time.monotonic() + 5
            while time.monotonic() < limit:
                while Gtk.events_pending():
                    Gtk.main_iteration_do(False)
                if predicate():
                    return
                time.sleep(.015)
            raise RuntimeError("Таймаут проверки " + label)

        def key(name):
            wait(lambda: window.is_active() and view.has_focus(), "фокуса GtkTextView")
            require(os.environ.get("AGENT_WORKSPACE_ID") == args.workspace, "Рабочий стол изменился")
            event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            event.window = view.get_window(Gtk.TextWindowType.TEXT)
            event.send_event = True
            event.keyval = Gdk.keyval_from_name(name)
            event.state = Gdk.ModifierType.CONTROL_MASK if len(name) == 1 else Gdk.ModifierType(0)
            event.set_device(display.get_default_seat().get_keyboard())
            view.event(event)
            wait(lambda: window.is_active() and view.has_focus(), "фокуса после ввода")

        def group(expected):
            wait(lambda: source() == expected, "раскладки " + expected)
            # Also let the GTK module receive Cinnamon's asynchronous confirmation.
            if args.cinnamon:
                until = time.monotonic() + .22
                wait(lambda: time.monotonic() >= until, "подтверждения Cinnamon")
                require(source() == expected, "Раскладка изменилась во время подтверждения")

        print(cli("--version").strip(), backend, flush=True)
        exercise(view, key, group)


def session():
    runtime = desk["ensure_desktop"](args.workspace)
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
    os.environ.update(NO_AT_BRIDGE="1", PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing")
    with ExitStack() as stack:
        if args.cinnamon:
            stack.enter_context(desk["cinnamon_desktop"](runtime))
            os.environ.pop("DISPLAY")
            os.environ.update(GDK_BACKEND="wayland", WAYLAND_DISPLAY="wayland-0", XDG_SESSION_TYPE="wayland")
        else:
            for kind in ("session", "system"):
                stack.enter_context(desk["private_bus"](runtime, kind))
            os.environ.update(GDK_BACKEND="x11", XDG_SESSION_TYPE="x11")
        require(cli("status").strip() == "Остановлен", "Профиль занят")
        hotkeys = {name: "<Control>" + letter for name, letter in KEYS.items()}
        for name, binding in hotkeys.items():
            cli("put", "hotkeys", name, binding)
        cli("put", "hotkeys", "case", "<Control>j", code=1)
        require(json.loads(cli("list", "hotkeys")) == hotkeys, "Конфликт изменил привязки")
        cli("remove", "hotkeys", "case")
        cli("remove", "hotkeys", "convert")
        cli("put", "hotkeys", "case", "<Control>j")
        cli("put", "hotkeys", "case", "<Control>k")
        cli("put", "hotkeys", "convert", "<Control>j")
        require(json.loads(cli("list", "hotkeys")) == hotkeys, "Ошибка переназначения")
        print("B07 Ctrl+J отклонён при конфликте, освобождён и переназначен", flush=True)
        cli("set", "expand", "true")
        cli("put", "expansions", "тст", PHRASE)
        cli("put", "expansions", "строка", "повтор")
        try:
            cli("start", "--headless")
            command = [args.binary, "run", "--", "/usr/bin/python3", "-B", Path(__file__).resolve(),
                       args.binary, "--workspace", args.workspace, "--fixture"]
            if args.cinnamon:
                command.append("--cinnamon")
            sp.run(command, timeout=40, check=True)
        finally:
            if cli("status").strip() != "Остановлен":
                cli("stop")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--cinnamon", action="store_true")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--fixture", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        require(args.binary.is_absolute() and args.binary.is_file()
                and args.binary.with_name("liblayout_switcher.so").is_file(), "Нужны бинарник и модуль GTK 3")
        if args.fixture:
            fixture()
        elif args.workspace:
            session()
        else:
            with tempfile.TemporaryDirectory(prefix="layout-probe45-") as root:
                desk["isolated"](Path(root).resolve(), args.binary, args.cinnamon, script=__file__, timeout=60)
    except (OSError, RuntimeError, sp.SubprocessError, KeyError, ValueError) as error:
        sys.exit(f"Проверка прервана — {error}")
