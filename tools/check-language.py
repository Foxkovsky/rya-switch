"""Physical key gestures and per-process layout memory on private GTK desktops.

The nested Wayland shell does not change its parent XKB group. Verify the
shell source and the actual letter separately. Never steer Xvfb to match it.
"""
import argparse
import ctypes as C
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import runpy
import select
import subprocess as sp
import sys
import tempfile
import time

DESK = runpy.run_path(str(Path(__file__).with_name("check-editor.py")))
need = DESK["require"]
wait = DESK["wait_until"]


def client(args):
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk
    need(os.environ.get("LAYOUT_SWITCHER_PID") == str(os.getpid()), "Модуль")
    window = Gtk.Window(title="Layout probe " + args.client)
    window.set_default_size(360, 140)
    field = Gtk.Entry() if args.client == "entry" else Gtk.TextView()
    window.add(field)

    def serve(_stream, _condition):
        cmd = sys.stdin.readline().strip()
        if not cmd or cmd == "quit":
            Gtk.main_quit()
            return False
        if cmd == "show":
            window.show_all()
            window.present()
            field.grab_focus()
        if cmd == "hide":
            window.hide()
        if cmd in ("password", "plain"):
            field.set_input_purpose(Gtk.InputPurpose.PASSWORD if cmd == "password" else Gtk.InputPurpose.FREE_FORM)
        if args.client == "entry":
            if cmd == "clear":
                field.set_text("")
            value = field.get_text()
        else:
            buf = field.get_buffer()
            if cmd == "clear":
                buf.set_text("")
            value = buf.get_text(*buf.get_bounds(), True)
        print(json.dumps([field.has_focus() and window.is_active() and window.get_mapped(), value]), flush=True)
        return True

    GLib.io_add_watch(sys.stdin, GLib.PRIORITY_DEFAULT, GLib.IO_IN, serve)
    Gtk.main()


@contextmanager
def editor(args, env, name):
    command = [args.binary, "run", "--", "/usr/bin/python3", "-B", Path(__file__).resolve(),
               args.binary, "--workspace", args.workspace, "--client", name]
    with DESK["process"](command, env=env, stdin=sp.PIPE, stdout=sp.PIPE, text=True) as proc:
        def send(cmd="status"):
            proc.stdin.write(cmd + "\n")
            proc.stdin.flush()
            need(select.select([proc.stdout], [], [], 5)[0], "Таймаут GTK")
            return json.loads(proc.stdout.readline())
        send()
        need(str(args.binary.with_name("liblayout_switcher.so")) in Path(f"/proc/{proc.pid}/maps").read_text(),
             "Нужный модуль не загружен")
        yield proc, send
        proc.stdin.write("quit\n")
        proc.stdin.flush()
        need(proc.wait(timeout=4) == 0, "Завершение GTK")


def real_windows(binary, env):
    # Xed is connected. Firefox is deliberately not instrumented. Its offline
    # form is a second application in which the user chooses the desktop source.
    apps = runpy.run_path(str(Path(__file__).with_name("check-apps.py")))
    xed_command, document = apps["command"]("xed", "x11")
    web_command, _ = apps["command"]("firefox", "x11")
    private = dict(env, MOZ_ENABLE_WAYLAND="0", MOZ_CRASHREPORTER_DISABLE="1")

    def active():
        return sp.check_output(["xdotool", "getactivewindow"], text=True).strip()

    def save(keys, text):
        keys.type([39], [37])
        wait(lambda: document.read_text().rstrip("\n") == text, "Документ Xed")
        need(keys.source() == "ru", "Ctrl+S также переключило язык")

    with ExitStack() as stack:
        def launch(command, args, log):
            app = stack.enter_context(apps["launched"](command, args, Path(log)))
            keyboard = apps["Keyboard"](app, None, None)
            stack.callback(keyboard.x.XCloseDisplay, keyboard.display)
            wait(keyboard.focused, "Активное окно " + log)
            time.sleep(.8)
            return keyboard

        xed = launch([binary, "run", "--", *xed_command], env, "xed.log")
        window = active()
        xed.type([50])
        wait(lambda: xed.source() == "ru", "Левый Shift в Xed")
        xed.type([39])
        save(xed, "ы")
        web = launch(web_command, private, "firefox.log")
        web.prepare(0)
        web.type([39])
        wait(lambda: web.focused() and "layout-test:s" in web.title, "Поле браузера EN")
        need(web.source() == "us" and window.isdigit(), "Переход из браузера")
        sp.run(["xdotool", "windowactivate", "--sync", window], check=True, timeout=4)
        wait(lambda: xed.focused() and xed.source() == "ru", "Возврат в Xed")
        xed.type([39])
        save(xed, "ыы")
        print("Xed → Firefox → Xed, клавиша S дала ы → s → ы", flush=True)


def exercise(args, shell=None):
    env = dict(os.environ, GDK_BACKEND="x11", XDG_SESSION_TYPE="x11")
    if shell:
        env.pop("DISPLAY")
        env.update(WAYLAND_DISPLAY="wayland-0", GDK_BACKEND="wayland", XDG_SESSION_TYPE="wayland")
    x = C.CDLL("libX11.so.6")
    xt = C.CDLL("libXtst.so.6")
    x.XOpenDisplay.restype = C.c_void_p
    x.XkbGetState.argtypes = [C.c_void_p, C.c_uint, C.c_void_p]
    x.XkbLockGroup.argtypes = [C.c_void_p, C.c_uint, C.c_uint]
    x.XSync.argtypes = [C.c_void_p, C.c_int]
    x.XCloseDisplay.argtypes = [C.c_void_p]
    xt.XTestFakeKeyEvent.argtypes = [C.c_void_p, C.c_uint, C.c_int, C.c_ulong]
    display = x.XOpenDisplay(None)
    need(display, "Нет Xvfb")

    def cli(*cmd):
        return sp.check_output([args.binary, *cmd], env=env, text=True, timeout=5).strip()

    def state():
        raw = C.create_string_buffer(64)
        need(x.XkbGetState(display, 256, raw) == 0, "Ошибка XKB")
        return raw.raw

    def source():
        return DESK["cinnamon_source"]() if shell else ("us", "ru", "de")[state()[0]]

    def expect(target):
        time.sleep(.15)
        actual = source()
        need(actual == target, f"Ожидался источник {target}, получен {actual}")

    def activate(target):
        if shell:
            rows = DESK["bus_call"]("session", "org.Cinnamon", "/org/Cinnamon", "GetInputSources")
            index = next(row[2] for row in rows if row[1] == target)
            sp.run(["busctl", "--address=" + env["DBUS_SESSION_BUS_ADDRESS"], "call",
                    "org.Cinnamon", "/org/Cinnamon", "org.Cinnamon", "ActivateInputSourceIndex",
                    "i", str(index)], check=True, timeout=4)
        else:
            need(x.XkbLockGroup(display, 256, ("us", "ru", "de").index(target)), "XKB")
            x.XSync(display, False)
        expect(target)

    def focused():
        if not send()[0]:
            return False
        win = sp.run(["xdotool", "getactivewindow"], text=True, capture_output=True).stdout.strip()
        if not win.isdigit():
            return False
        info = sp.check_output(["xprop", "-id", win, "_NET_WM_PID", "_NET_WM_NAME"], text=True)
        return f" = {(shell or process).pid}\n" in info and ("cinnamon" if shell else "Layout probe") in info

    def show(item):
        nonlocal process, send
        process, send = item
        send("show")
        wait(focused, "Фокус GTK")
        time.sleep(.4)

    def hide():
        send("hide")
        wait(lambda: not send()[0], "Потеря фокуса")
        time.sleep(.18)

    def key(code, down):
        need(focused(), "Чужой фокус")
        need(xt.XTestFakeKeyEvent(display, code, down, 0), "XTest")
        x.XSync(display, False)
        time.sleep(.025)

    def tap(code, hold=0):
        key(code, True)
        time.sleep(hold)
        key(code, False)

    def letter(expected, shift=False):
        send("clear")
        if shift:
            key(50, True)
        tap(39)
        if shift:
            key(50, False)
        time.sleep(.12)
        actual = send()[1]
        need(actual == expected, f"Клавиша S дала {actual!r}, ожидалось {expected!r}")

    def sample(layout):
        expect(layout)
        # A separate oracle for key delivery to a nested client.
        value = "s" if shell or layout == "us" else "ы"
        letter(value)
        print(env["GDK_BACKEND"], process.pid, layout, repr(value), flush=True)

    process = send = None
    need(cli("status") == "Остановлен", "Профиль занят")
    for option, value in [("single-line", "true"), ("notifications", "false"), ("tap-shift-left", "ru"),
                          ("tap-shift-right", "en"), ("tap-ctrl-left", "toggle"), ("tap-ctrl-right", "toggle"),
                          ("tap-alt-left", "ru"), ("tap-alt-right", "en")]:
        cli("set", option, value)
    start = ("start",) if args.gui else ("start", "--headless")
    cli(*start)
    try:
        with ExitStack() as stack:
            first = stack.enter_context(ExitStack())
            doc = first.enter_context(editor(args, env, "text"))
            field = stack.enter_context(editor(args, env, "entry"))
            show(doc)
            activate("us")
            for code, target in [(50, "ru"), (62, "us"), (37, "ru"), (105, "us"), (64, "ru"), (108, "us")]:
                tap(code)
                print("tap", code, source(), flush=True)
                expect(target)
            tap(50, .4)
            expect("us")
            letter("S", shift=True)
            expect("us")
            key(37, True)
            tap(38)  # Ctrl+A
            key(37, False)
            expect("us")
            tap(39)
            need(send()[1] == "s", "Ctrl+A не выделил текст")
            cli("put", "hotkeys", "switch", "space")
            tap(65)
            expect("ru")
            tap(65)
            expect("us")
            cli("remove", "hotkeys", "switch")
            cli("pause")
            tap(50)
            expect("us")
            cli("resume")
            send("password")
            tap(50)
            expect("us")
            send("plain")
            cli("put", "exceptions", "title:Layout probe", "all")
            tap(50)
            expect("us")
            cli("remove", "exceptions", "title:Layout probe")
            if not shell:
                activate("de")
                tap(50)
                expect("de")
                activate("us")
            print("Модификаторы, удержание, сочетания и запреты проверены", flush=True)
            hide()
            cli("set", "language", "app")
            show(doc)
            tap(50)
            sample("ru")
            hide()
            show(field)
            tap(62)
            sample("us")
            hide()
            show(doc)
            sample("ru")
            hide()
            show(field)
            sample("us")
            hide()
            # Close the RU editor. The same executable must start clean in EN.
            first.close()
            doc = stack.enter_context(editor(args, env, "text"))
            show(doc)
            sample("us")
            hide()
            for mode, target in (("global", "ru"), ("system", "us")):
                cli("set", "language", mode)
                show(doc)
                activate("ru")
                hide()
                activate("us")  # simulate a desktop with per-window groups
                show(field)
                sample(target)
                hide()
            print("app, global, system и новый процесс проверены", flush=True)
            show(doc)
            activate("us")
            cli("set", "caps-action", "disable")
            tap(66)
            need(state()[9] & 2, "Caps Lock не включён в тестовом Xvfb")
            letter("s")
            letter("S", shift=True)
            cli("pause")
            letter("S")
            cli("resume")
            send("password")
            letter("S")
            send("plain")
            cli("put", "exceptions", "title:Layout probe", "all")
            letter("S")
            cli("remove", "exceptions", "title:Layout probe")
            letter("s")
            tap(66)
            cli("set", "caps-action", "scroll")
            tap(78)
            letter("S")
            letter("s", shift=True)
            tap(78)
            letter("s")
            cli("set", "caps-action", "toggle")
            tap(66)
            expect("ru")
            tap(66)
            expect("us")
            cli("set", "caps-action", "scroll")
            tap(78)
            letter("S")
            need(cli("stop") == "Остановлен", "Остановка")
            letter("s")
            tap(78)
            letter("s")
            tap(66)
            letter("S")
            tap(66)
            letter("s")
            tap(50)
            expect("us")
            print("Локальная обработка Caps/Scroll и штатный ввод после stop проверены", flush=True)
        if not shell and args.apps:
            cli("set", "language", "app")
            cli("set", "caps-action", "system")
            cli(*start)
            real_windows(args.binary, env)
    finally:
        if cli("status") != "Остановлен":
            cli("stop")
        x.XCloseDisplay(display)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--cinnamon", action="store_true")
    parser.add_argument("--apps", action="store_true", help="Также открыть Xed и отдельный Firefox в X11")
    parser.add_argument("--gui", action="store_true", help="Использовать графический процесс переключателя")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--client", choices=["text", "entry"], help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.apps and args.cinnamon:
        parser.error("--apps требует X11")
    args.binary = args.binary.resolve(strict=True)
    if not args.workspace:
        with tempfile.TemporaryDirectory(prefix="layout-language-") as root:
            extra = (["--apps"] if args.apps else []) + (["--gui"] if args.gui else [])
            DESK["isolated"](Path(root).resolve(), args.binary, args.cinnamon, script=__file__,
                             timeout=85, extra=extra)
        return
    if args.client:
        need(os.environ.get("AGENT_WORKSPACE_ID") == args.workspace
             and Path(os.environ["XDG_RUNTIME_DIR"]).name == args.workspace, "Рабочий стол")
        return client(args)
    runtime = DESK["ensure_desktop"](args.workspace)
    os.environ.update(GSETTINGS_BACKEND="memory", NO_AT_BRIDGE="1", PULSE_SERVER=f"unix:{runtime}/none",
                      PIPEWIRE_REMOTE="missing", PYTHONDONTWRITEBYTECODE="1")
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru,de"], check=True)
    if args.cinnamon:
        with DESK["cinnamon_desktop"](runtime) as shell:
            exercise(args, shell)
    else:
        with DESK["private_bus"](runtime, "session"), DESK["private_bus"](runtime, "system"):
            exercise(args)


if __name__ == "__main__":
    main()
