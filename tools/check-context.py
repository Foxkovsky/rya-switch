"""Check an installed CLI and the focused GTK 3 view on disposable desktops."""
import argparse
import concurrent.futures
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import time

spec = importlib.util.spec_from_file_location("editor", Path(__file__).with_name("check-editor.py"))
desk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desk)
require = desk.require


def cli(*args, expected=0, data="", env=None):
    r = sp.run([binary, *args], input=data.encode(), capture_output=True, timeout=7, env=env)
    require(r.returncode == expected and bool(r.stderr) == bool(expected)
            and (not expected or not r.stdout), f"{args[0]} — код {r.returncode}, ожидался {expected}")
    return r.stdout.decode()


def no_display(root):
    env = dict(PATH="/usr/bin:/bin", LANG="C.UTF-8", HOME=str(root), XDG_CONFIG_HOME=str(root))

    def cmd(*a, **kwargs):
        return cli(*a, **kwargs, env=env)

    require("нет графической сессии" in cmd("doctor"), "doctor")
    cmd("set", "auto", "false")
    require(cmd("get", "auto") == "false\n", "профиль")
    cmd("put", "rules", "hello", "keep")
    cmd("put", "exceptions", "xed", "auto")
    require(json.loads(cmd("list", "rules")) == {"hello": "keep"}, "правила")
    require(json.loads(cmd("list", "exceptions")) == {"xed": "auto"}, "исключения")
    for lang, before, after in (("EN", "ghbdtn\n", "привет\n"), ("RU", "руддщ\r\n\n", "hello\r\n\n"),
                                ("EN", "", ""), ("EN", "ghbdtn\nghbdtn", "привет\nпривет")):
        require(cmd("convert", lang, data=before) == after, "границы потока")
    for args, code in [(("unknown",), 2), (("set", "auto", "maybe"), 1), (("start",), 3),
                       (("show",), 3), (("start", "--headless"), 3), (("pause",), 3)]:
        cmd(*args, expected=code)
    require(cmd("status") == "Остановлен\n" and cmd("get", "auto") == "false\n", "статус")
    print("Без дисплея — профиль, потоки и коды 0/1/2/3 проверены")


def fixture():
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gio, Gtk
    require(os.environ.get("LAYOUT_SWITCHER_PID") == str(os.getpid()), "Модуль редактора")
    app_id = "org.example.LayoutSwitcherContext"
    app = Gtk.Application(application_id=app_id, flags=Gio.ApplicationFlags.NON_UNIQUE)
    require(app.register(None), "Регистрация тестового приложения")
    window = Gtk.Window(title="Sample editor", application=app)
    view = Gtk.TextView()
    window.add(view)
    window.set_default_size(420, 280)
    window.show_all()
    view.grab_focus()
    b = view.get_buffer()
    board = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)

    def settle(ready=lambda: True):
        limit = time.monotonic() + 4
        while True:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            if ready():
                return
            require(time.monotonic() < limit, "Фокус или состояние окна")
            time.sleep(.015)

    def focused():
        return window.is_active() and view.has_focus()

    def fill(value, selection=None):
        b.set_text(value)
        if selection:
            b.select_range(*(b.get_iter_at_offset(i) for i in selection))

    def check(value, step, selection=None):
        require(b.get_text(*b.get_bounds(), True) == value, step)
        marks = b.get_insert(), b.get_selection_bound()
        require(tuple(b.get_iter_at_mark(m).get_offset() for m in marks) ==
                (selection or (len(value), len(value))), step + " — курсор/выделение")

    def key(name):
        settle(focused)
        require(os.environ.get("AGENT_WORKSPACE_ID") == args.workspace, "Рабочий стол")
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.window = view.get_window(Gtk.TextWindowType.TEXT)
        event.send_event = True
        event.keyval = Gdk.keyval_from_name(name)
        event.state = Gdk.ModifierType.CONTROL_MASK if len(name) == 1 else Gdk.ModifierType(0)
        event.set_device(Gdk.Display.get_default().get_default_seat().get_keyboard())
        view.event(event)
        settle()

    settle(focused)
    check_sources(key, fill, check, settle)
    board.set_text("ruk", -1)
    fill("ёж🙂ghbdtn\nvbh🙂я", (3, 13))
    key("m")
    check("ёж🙂привет\nмир🙂я", "диапазон", (3, 13))
    key("u")
    check("ёж🙂ghbdtn\nvbh🙂я", "отмена выделения", (3, 13))
    for before, after, code in [("пРИВЕТ-2", "Привет-2", "i"), ("рук", "ruk", "t"),
                                ("privet", "привет", "t"), ("42", "Сорок два", "w"),
                                ("21,05", "Двадцать один рубль 05 копеек", "w"),
                                ("21-05", "Двадцать один рубль 05 копеек", "w")]:
        fill("🙂" + before + "🙂", (len(before)+1, 1))
        key(code)
        check("🙂" + after + "🙂", "преобразование " + code, (len(after)+1, 1))
        key("u")
        check("🙂" + before + "🙂", "отмена " + code, (len(before)+1, 1))
    require(board.wait_for_text() == "ruk", "Потерян буфер")
    fill("ghbdtn ")
    key("m")
    check("привет ", "последнее слово")
    key("u")
    check("ghbdtn ", "отмена слова")
    print("GTK — диапазон, курсор, перенос, регистр, транслитерация, суммы, отмена", flush=True)

    def boundary(word, expected, sep="space"):
        fill(word)
        key(sep)
        check(expected, "граница " + sep)

    boundary("ghbdtn", "привет ")
    key("u")
    check("ghbdtn ", "отмена автоисправления")
    for word, result in [("руддщ", "hello "), ("her", "her "), ("рук", "рук "), ("abc", "demo abc "),
                         ("xabc", "xabc "), ("фис", "demo abc "), ("ПРивет", "Привет "),
                         ("пРИВЕТ", "Привет "), ("ГОСТ", "ГОСТ "), ("HTTP", "HTTP ")]:
        boundary(word, result)
    boundary("abc", "demo abc\n", "Return")
    key("u")
    check("abc\n", "отмена автозамены")
    boundary("abc", "demo abc\t", "Tab")
    cli("put", "expansions", "abbr", "привет")
    boundary("ghbdtn", "ghbdtn\t", "Tab")
    cli("remove", "expansions", "abbr")
    boundary("раз ", "раз, ")
    key("u")
    check("раз  ", "отмена запятой")
    fill("🙂2.1🙂", (1, 4))
    key("w")
    check("🙂2.1🙂", "отказ неверного формата", (1, 4))
    cli("set", "auto", "false")
    boundary("ghbdtn", "ghbdtn ")
    key("m")
    check("привет ", "ручное действие без автоматики")
    cli("set", "auto", "true")
    cli("pause")
    cli("resume")
    key("u")
    check("привет ", "устаревшая отмена")
    cli("pause")
    boundary("ghbdtn", "ghbdtn ")
    boundary("abc", "abc ")
    cli("resume")
    for mode in ("all", "auto"):
        cli("put", "exceptions", "title:Sample", mode)
        boundary("ghbdtn", "ghbdtn ")
        key("m")
        check("ghbdtn " if mode == "all" else "привет ", "исключение " + mode)
    cli("put", "exceptions", "title:", "all", expected=1)
    require(json.loads(cli("list", "exceptions"))["title:Sample"] == "auto", "Отказ с потерей исключения")
    cli("put", "exceptions", "title:Sample", "all")
    cli("pause")
    cli("resume")
    boundary("abc", "abc ")
    window.set_title("Allowed")
    boundary("abc", "demo abc ")
    window.set_title("Sample editor")
    cli("remove", "exceptions", "title:Sample")
    boundary("ghbdtn", "привет ")
    executable = Path("/proc/self/exe").resolve(strict=True)
    for selector in (str(executable), f"dir:{executable.parent}", "id:" + app_id):
        # A partial filename, directory component or application ID is not a match.
        cli("put", "exceptions", selector[:-1], "all")
        boundary("ghbdtn", "привет ")
        cli("remove", "exceptions", selector[:-1])
        for mode in ("all", "auto"):
            cli("put", "exceptions", selector, mode)
            boundary("ghbdtn", "ghbdtn ")
            key("m")
            check("ghbdtn " if mode == "all" else "привет ", f"{selector} / {mode}")
        cli("remove", "exceptions", selector)
        boundary("ghbdtn", "привет ")
    print("GTK — исключения по пути, каталогу и ID, неполное совпадение, all, auto, удаление", flush=True)
    # The exception scenarios above finish in RU. Start the password test
    # with a confirmed EN source for its synthetic English keystrokes.
    if os.environ["GDK_BACKEND"] == "wayland":
        settle(lambda: desk.cinnamon_source() == "ru")
        cli("put", "hotkeys", "switch", "<Control>q")
        key("q")
        settle(lambda: desk.cinnamon_source() == "us")
        cli("remove", "hotkeys", "switch")
    cli("set", "learning", "true")
    cli("diary", "enable")
    cli("history", "enable")
    cli("set", "history-persist", "true")
    view.set_input_purpose(Gtk.InputPurpose.PASSWORD)
    boundary("abc", "abc ")
    boundary("ghbdtn", "ghbdtn ")
    fill("ghbdtn", (0, 6))
    key("m")
    check("ghbdtn", "защита ручной команды", (0, 6))
    for db in ("history", "diary"):
        require(json.loads(cli(db, "status"))["entries"] == 0, "Данные попали в журнал")
        cli(db, "disable")
    require("ghbdtn" not in cli("list", "rules"), "Автоматическое обучение в защищённом поле")
    cli("set", "learning", "false")
    view.set_input_purpose(Gtk.InputPurpose.FREE_FORM)
    boundary("ghbdtn", "привет ")
    other = Gtk.Window(title="Another editor")
    second = Gtk.TextView()
    other.add(second)
    other.show_all()
    other.present()
    second.grab_focus()
    settle(lambda: other.is_active() and second.has_focus())
    require(not focused(), "Переход между окнами")
    other.hide()
    window.present()
    view.grab_focus()
    settle(focused)
    key("u")
    check("привет ", "отмена после смены окна")
    print("GTK — автозамены, пробелы, Tab, Enter, пауза, защита, два окна", flush=True)
    fill("ёж🙂", (1, 2))
    window.hide()
    other.show_all()
    other.present()
    settle(other.is_active)
    window.show_all()
    window.present()
    view.grab_focus()
    settle(focused)
    # Register after the module's focus hook, before GTK's own default shortcuts.
    received = []

    def app_shortcut(_widget, event):
        name = Gdk.keyval_name(event.keyval)
        if name in ("b", "n") and event.state == Gdk.ModifierType.CONTROL_MASK:
            received.append(name)
            return True
        return False

    view.connect("key-press-event", app_shortcut)
    key("b")
    settle(window.is_maximized)
    require(not other.is_maximized(), "Чужое окно развёрнуто")
    key("b")
    settle(lambda: not window.is_maximized())
    check("ёж🙂", "размер окна", (1, 2))
    require(board.wait_for_text() == "ruk", "Буфер после работы с окнами")
    if os.environ["GDK_BACKEND"] == "x11":
        # A fixed-size window has no maximize action in Metacity. The WM
        # refuses the request without changing the app or its selection.
        window.set_resizable(False)
        ready = time.monotonic() + .25
        settle(lambda: time.monotonic() >= ready)
        key("b")
        ready = time.monotonic() + .35
        settle(lambda: time.monotonic() >= ready)
        require(focused() and not window.is_maximized() and not other.is_maximized(),
                "Оконный менеджер изменил размер фиксированного окна")
        check("ёж🙂", "отказ в развороте", (1, 2))
        require(board.wait_for_text() == "ruk", "Изменён буфер при отказе в развороте")
        window.set_resizable(True)
        print("X11 — разворот окна фиксированного размера отклонён", flush=True)
    key("n")
    settle(lambda: not focused())
    if os.environ["GDK_BACKEND"] == "x11":
        settle(lambda: window.get_window().get_state() & Gdk.WindowState.ICONIFIED)
        require(not other.get_window().get_state() & Gdk.WindowState.ICONIFIED,
                "Свёрнуто другое окно")
    window.hide()
    window.unmaximize()
    window.deiconify()
    window.show_all()
    other.hide()
    window.present()
    view.grab_focus()
    settle(focused)
    check("ёж🙂", "сворачивание", (1, 2))
    require(not received and board.wait_for_text() == "ruk", "Сочетания или буфер до stop")
    print("GTK — активное окно, разворот и сворачивание", flush=True)
    board.clear()
    key("j")
    require(board.wait_for_text() is None, "Изменён пустой буфер")
    from gi.repository import GdkPixbuf
    icon = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 1, 1)
    icon.fill(0x55AA33FF)
    board.set_image(icon)
    key("k")
    require(board.wait_for_image().get_pixels()[:3] == bytes((85, 170, 51)), "Потерян нетекстовый буфер")
    board.set_text("рук", -1)
    key("j")
    require(board.wait_for_text() == "her", "раскладка буфера")
    board.set_text("рук", -1)
    key("k")
    require(board.wait_for_text() == "ruk", "транслитерация буфера")
    fill("abc ")
    key("p")
    check("abc ruk", "вставка")
    check_learning(boundary, key, check)
    print("GTK — буфер, обучение с отказом и согласием", flush=True)

    fill("ёж🙂", (1, 2))
    board.set_text("ruk", -1)
    require(cli("stop") == "Остановлен\n" and cli("status") == "Остановлен\n", "Остановка службы")
    bindings = json.loads(cli("list", "hotkeys"))
    require(bindings["maximize"] == "<Control>b" and bindings["minimize"] == "<Control>n",
            "После stop изменились настройки")
    flags = Gdk.WindowState.ICONIFIED | Gdk.WindowState.MAXIMIZED
    require(focused() and not window.get_window().get_state() & flags, "Окно после stop")
    for name in "bn":
        key(name)
        ready = time.monotonic() + .3
        settle(lambda: time.monotonic() >= ready)
        require(received == [name], "Приложение не получило Ctrl+" + name)
        received.clear()
        require(focused() and window.get_mapped() and not window.get_window().get_state() & flags,
                "Состояние окна изменилось после stop")
        check("ёж🙂", "после stop / Ctrl+" + name, (1, 2))
        require(board.wait_for_text() == "ruk", "Буфер после stop")
    print("GTK — после stop Ctrl+B и Ctrl+N дошли до приложения, окно и данные сохранены", flush=True)
    window.destroy()
    other.destroy()


def check_sources(key, fill, check, settle):
    cli("put", "hotkeys", "switch", "<Control>q")
    if os.environ["GDK_BACKEND"] == "x11":
        import ctypes as c
        x = c.CDLL("libX11.so.6")
        x.XOpenDisplay.restype = c.c_void_p
        x.XkbGetState.argtypes = [c.c_void_p, c.c_uint, c.c_void_p]
        x.XkbLockGroup.argtypes = [c.c_void_p, c.c_uint, c.c_uint]
        x.XSync.argtypes = [c.c_void_p, c.c_int]
        x.XCloseDisplay.argtypes = [c.c_void_p]
        d = x.XOpenDisplay(None)
        require(d, "Нет X11")

        def source():
            state = c.create_string_buffer(64)
            require(x.XkbGetState(d, 256, state) == 0, "XKB")
            return ["us", "ru", "de"][state.raw[0]]

        for group in [2, 0]:
            require(x.XkbLockGroup(d, 256, group), "Смена группы")
            x.XSync(d, False)
            if group == 2:
                key("q")
                require(source() == "de", "Третий язык")
    else:
        source = desk.cinnamon_source
        # Allow the editor to finish its asynchronous GetInputSources call.
        ready = time.monotonic() + 0.6
        settle(lambda: time.monotonic() > ready)
    settle(lambda: source() == "us")
    for lang in ["ru", "us"]:
        print("Переключение", source(), "→", lang, flush=True)
        key("q")
        settle(lambda: source() == lang)
        ready = time.monotonic() + 0.3
        settle(lambda: time.monotonic() > ready)
    for setting, lang in [("false", "us"), ("true", "ru")]:
        cli("set", "switch-selection", setting)
        fill("🙂ghbdtn🙂", (1, 7))
        key("m")
        ready = time.monotonic() + 0.3
        settle(lambda: time.monotonic() > ready)
        settle(lambda: source() == lang)
        check("🙂привет🙂", "группа выделения", (1, 7))
        key("u")
        settle(lambda: source() == "us")
        check("🙂ghbdtn🙂", "группа отмены", (1, 7))
        ready = time.monotonic() + 0.3
        settle(lambda: time.monotonic() > ready)
    if os.environ["GDK_BACKEND"] == "x11":
        x.XCloseDisplay(d)
    cli("remove", "hotkeys", "switch")
    print("GTK — источники, переключение выделения и отмена", flush=True)


def check_learning(boundary, key, check):
    cli("set", "learning", "true")
    for action in ("r", "y"):
        for _ in range(2):
            boundary("ghbdtn", "привет ")
            key("u")
            check("ghbdtn ", "отмена при обучении")
        key(action)
        require(("ghbdtn" in json.loads(cli("list", "rules"))) == (action == "y"), "согласие")
    boundary("ghbdtn", "ghbdtn ")
    cli("remove", "rules", "ghbdtn")
    boundary("ghbdtn", "привет ")


def session():
    require(cli("status") == "Остановлен\n", "Чужой профиль")
    try:
        with concurrent.futures.ThreadPoolExecutor(5) as pool:
            states = list(pool.map(lambda _: cli("start", "--headless"), range(5)))
        pid = re.search(r"PID (\d+)", states[0])[1]
        require(all("без окна и трея" in state and state.endswith("PID "+pid+"\n")
                    for state in [*states, cli("status"), cli("start")]), "Единственный процесс")
        cli("show", expected=3)
        require(cli("pause").startswith("Пауза") and cli("resume").startswith("Работает"), "Пауза")
        for key in ["double-space", "double-caps", "caps-lock"]:
            cli("set", key, "true")
        for action, letter in zip("convert undo case translit words copy-convert copy-translit paste-plain accept-rule reject-rule maximize minimize".split(),
                                  "muitwjkpyrbn", strict=True):
            cli("put", "hotkeys", action, "<Control>" + letter)
        cli("put", "expansions", "abc", "demo abc")
        cli("put", "rules", "HTTP", "keep")
        cli("put", "exceptions", "unused", "all")
        require(cli("stop") == "Остановлен\n", "stop")
        require(cli("status") == "Остановлен\n", "остановка")
        require(not cli("start", "--headless").endswith("PID "+pid+"\n"), "Новый экземпляр")
        require(json.loads(cli("list", "exceptions")) == {"unused":"all"} and
                json.loads(cli("list", "rules")) == {"HTTP":"keep"}, "Сохранность профиля")
        print(os.environ["GDK_BACKEND"], "— одновременный запуск ×5, пауза, остановка, перезапуск", flush=True)
        sp.run([binary, "run", "--", "/usr/bin/python3", "-B", Path(__file__).resolve(), binary,
                "--workspace", args.workspace, "--fixture"], timeout=35).check_returncode()
    finally:
        if cli("status") != "Остановлен\n":
            cli("stop")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--fixture", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--cinnamon", action="store_true")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    if not args.workspace:
        with tempfile.TemporaryDirectory(prefix="layout-context-") as tmp:
            no_display(Path(tmp))
            desk.isolated(Path(tmp), binary, args.cinnamon, script=__file__, timeout=60)
    elif args.fixture:
        fixture()
    else:
        runtime = desk.ensure_desktop(args.workspace)
        sp.run(["setxkbmap", "-option", "", "-layout", "us,ru,de"], check=True)
        if args.cinnamon:
            with desk.cinnamon_desktop(runtime):
                os.environ.pop("DISPLAY")
                os.environ.update(GDK_BACKEND="wayland", WAYLAND_DISPLAY="wayland-0", XDG_SESSION_TYPE="wayland")
                session()
        else:
            os.environ.update(GDK_BACKEND="x11", XDG_SESSION_TYPE="x11")
            session()
