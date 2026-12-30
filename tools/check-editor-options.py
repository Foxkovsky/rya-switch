"""Exercise the GTK 3 editor module with a private test profile and synthetic text."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
import time

desk = runpy.run_path(str(Path(__file__).with_name("check-editor.py")))
need = desk["require"]


def cli(*command, success=True):
    result = sp.run([args.binary, *command], text=True, capture_output=True, timeout=6)
    need((result.returncode == 0) == success, f"Команда {command} — {result.stderr}")
    return result.stdout.strip()


def fixture():
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    need(args.workspace and os.environ.get("AGENT_WORKSPACE_ID") == runtime.name == args.workspace
         and runtime.parent.name == "agent-workspace-linux" and (runtime / "control.sock").is_socket()
         and os.environ.get("DBUS_SESSION_BUS_ADDRESS") == f"unix:path={runtime}/session.sock"
         and os.environ.get("LAYOUT_SWITCHER_PID") == str(os.getpid())
         and Path.home() == Path.cwd() / "home", "Изолированный процесс не подтверждён")
    if args.cinnamon:
        need("DISPLAY" not in os.environ and os.environ.get("WAYLAND_DISPLAY") == "wayland-0"
             and (runtime / "wayland-0").is_socket(), "Не подтверждён вложенный Wayland")
    else:
        desk["ensure_desktop"](args.workspace)
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GLib, GObject, Gtk

    display = Gdk.Display.get_default()
    backend = display.__gtype__.name
    need(backend == ("GdkWaylandDisplay" if args.cinnamon else "GdkX11Display"), "Чужой дисплей")
    win = Gtk.Window(title="Sample editor")
    view = Gtk.TextView()
    win.add(view)
    win.set_default_size(420, 220)
    win.show_all()
    win.present()
    view.grab_focus()
    buf = view.get_buffer()
    keyboard = display.get_default_seat().get_keyboard()

    def wait(ready, message, delay=0):
        start = time.monotonic()
        while time.monotonic() - start < 4:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            if time.monotonic() - start >= delay and ready():
                return
            time.sleep(.01)
        raise RuntimeError(message)

    def focus(delay=0):
        wait(lambda: win.is_active() and view.has_focus(), "Фокус тестового окна", delay)

    def fill(value, select=False):
        buf.set_text(value)
        if select:
            buf.select_range(*buf.get_bounds())

    def check(value, step, caret=None):
        actual = buf.get_text(*buf.get_bounds(), True)
        need(actual == value, f"{step} — {actual!r}")
        if caret is not None:
            need(buf.get_iter_at_mark(buf.get_insert()).get_offset() == caret, f"Курсор — {step}")

    def key(name, ctrl=False, release=False):
        focus()
        need(os.environ.get("AGENT_WORKSPACE_ID") == args.workspace, "Рабочий стол")
        event = Gdk.Event.new(Gdk.EventType.KEY_RELEASE if release else Gdk.EventType.KEY_PRESS)
        event.window = view.get_window(Gtk.TextWindowType.TEXT)
        event.send_event = True
        event.keyval = Gdk.keyval_from_name(name)
        event.hardware_keycode = {"BackSpace": 22, "Delete": 119, "Left": 113, "Right": 114,
                                  "Tab": 23, "Return": 36, "space": 65}.get(name, 0)
        event.state = Gdk.ModifierType.CONTROL_MASK if ctrl else Gdk.ModifierType(0)
        event.set_device(keyboard)
        view.event(event)
        focus()

    def command(name):
        key(name, ctrl=True)

    def dialog(letter, response, change=None):
        seen, errors = [], []

        def respond():
            for d in Gtk.Window.list_toplevels():
                if not isinstance(d, Gtk.Dialog) or not d.is_active() or d.get_transient_for() != win:
                    continue
                try:
                    need(os.environ["AGENT_WORKSPACE_ID"] == args.workspace, "Стол диалога")
                    expected = "Новый шаблон" if letter == "a" else "Вставить шаблон"
                    need(d.get_title() == expected, "Иной запрос")
                    seen.append(True)
                    fields = d.get_content_area().get_children()
                    if letter == "a":
                        a, b = [w for w in fields if isinstance(w, Gtk.Entry)]
                        need(b.get_text() == "Ответ ()", "Выделение не передано")
                        a.set_text("resp")
                        b.grab_focus_without_selecting()
                        b.set_position(7)
                    else:
                        choice = next(w for w in fields if isinstance(w, Gtk.ComboBoxText))
                        need(choice.set_active_id("resp"), "Нет сокращения")
                    if change:
                        change()
                    d.get_widget_for_response(response).clicked()
                except Exception as error:
                    errors.append(str(error))
                    d.response(Gtk.ResponseType.CANCEL)
            return True

        timer = GLib.timeout_add(25, respond)
        try:
            command(letter)
        finally:
            GLib.source_remove(timer)
        need(seen == [True] and not errors, f"Диалог {letter} — {errors}")
        focus(.08)

    focus(.65 if args.cinnamon else .15)
    print(cli("--version"), backend, flush=True)
    for word in ("her", "ghbdtn"):
        fill("")
        for ch in word:
            key(ch)
            key(ch, release=True)
        focus(.26)
        check("привет" if word == "ghbdtn" else word, "A01 до пробела")
    key("space")
    check("привет ", "W2 пробел")
    command("u")
    check("ghbdtn ", "Отмена ранней правки")
    print("A01 — her, ghbdtn до пробела, разделитель и отмена", flush=True)

    cli("set", "auto", "false")
    fill("ghbdtn")
    key("space")
    check("ghbdtn ", "Ручной режим")
    command("j")
    check("привет ", "Исправление при выключенной автоматике")
    command("u")
    cli("set", "hotkeys-with-auto", "true")
    command("j")
    check("ghbdtn ", "Общее отключение сочетаний")
    cli("reset", "hotkeys-with-auto")
    cli("put", "hotkeys", "convert-word", "<Control>j", success=False)
    cli("remove", "hotkeys", "convert")
    cli("put", "hotkeys", "convert-word", "<Control>j")
    fill("ghbdtn", True)
    command("j")
    check("ghbdtn", "Отдельная команда слова")
    command("k")
    check("привет", "Отдельная команда выделения")
    command("u")
    fill("ghbdtn")
    command("k")
    check("ghbdtn", "Нет выделения")
    command("j")
    check("привет", "Отдельная команда слова")
    command("u")
    cli("set", "auto", "true")
    for letter, setting in [("o", "auto"), ("s", "sounds")]:
        original = cli("get", setting)
        command(letter)
        need(cli("get", setting) != original, f"IPC {setting}")
        command(letter)
        need(cli("get", setting) == original, f"Возврат {setting}")
    print("A03, B07 — общее отключение, слово, выделение, конфликт, звук и автоматика", flush=True)

    cli("put", "expansions", "abc", "Тест")
    for option, name, suffix in (("backspace", "BackSpace", " "), ("delete", "Delete", " "),
                                 ("arrows", "Left", " "), ("tab", "Tab", "\t"),
                                 ("enter", "Return", "\n")):
        for enabled in (True, False):
            cli("set", "ignore-" + option, str(enabled).lower())
            fill("abc!" if option in ("backspace", "delete") else "abc")
            if option == "delete":
                buf.place_cursor(buf.get_iter_at_offset(3))
            key(name)
            if option == "arrows":
                key("Right")
            if suffix == " ":
                key("space")
            check(("abc" if enabled else "Тест") + suffix, f"A07 {option} {enabled}")
    fill("abc")
    focus()
    need(os.environ.get("AGENT_WORKSPACE_ID") == args.workspace, "Рабочий стол мыши")
    for kind in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):
        event = Gdk.Event.new(kind)
        event.window = view.get_window(Gtk.TextWindowType.TEXT)
        event.send_event = True
        event.button = 1
        event.x, event.y = 80, 8
        event.set_device(display.get_default_seat().get_pointer())
        view.event(event)
    buf.place_cursor(buf.get_end_iter())
    key("space")
    check("abc ", "Сброс после мыши")
    fill("abc")
    command("l")
    key("space")
    check("abc ", "Сброс после переключения")
    print("A07 — оба состояния пяти запретов, мышь и смена языка", flush=True)
    accept = Gtk.ResponseType.ACCEPT
    fill("Ответ ()", True)
    dialog("a", accept)
    need(json.loads(cli("list", "expansions"))["resp"] == "Ответ ({cursor})", "Маркер каретки")
    shown = []

    def mapped(widget):
        if isinstance(widget, Gtk.Label) and widget.get_text() == "Шаблон вставлен":
            shown.append(True)
        return True

    hook = GObject.add_emission_hook(Gtk.Widget, "map", mapped)
    for hints in ("true", "false"):
        shown.clear()
        cli("set", "expansion-hints", hints)
        fill("🙂 ")
        dialog("p", accept)
        check("🙂 Ответ ()", "Меню шаблонов", 9)
        command("u")
        check("🙂 ", "Отмена вставки")
        fill("resp")
        key("space")
        check("Ответ ()", "Раскрытие с кареткой", 7)
        command("u")
        check("resp", "Отмена раскрытия")
        need(len(shown) == (2 if hints == "true" else 0), f"Подсказки {hints} — {len(shown)}")
    GObject.remove_emission_hook(Gtk.Widget, "map", hook)
    fill("до", True)
    dialog("p", accept)
    check("Ответ ()", "Замена выделения", 7)
    command("u")
    check("до", "Возврат выделения")
    need(buf.get_has_selection(), "Отмена не вернула выделение")
    dialog("p", Gtk.ResponseType.CANCEL)
    check("до", "Отмена меню")
    dialog("p", accept, lambda: fill("другой текст"))
    check("другой текст", "Защита нового текста")
    cli("reset", "hotkeys")
    need(json.loads(cli("list", "hotkeys")) == {}, "Сброс назначений")
    print("C05 — выделение, каретка, меню, подсказки, отмена и устаревшая вставка", flush=True)
    win.destroy()


def xed(shell):
    apps = runpy.run_path(str(Path(__file__).with_name("check-apps.py")))
    command, path = apps["command"]("xed", "wayland" if shell else "x11")
    trace = Path("xed.log")
    env = dict(os.environ, WAYLAND_DEBUG="client") if shell else dict(os.environ)
    with apps["launched"]([args.binary, "run", "--", *command], env, trace) as app:
        k = apps["Keyboard"](app, shell, trace)

        def verify(step, text, source):
            need(k.focused() and k.source() == source, f"Xed {step} — язык")
            k.type([39], [37])
            desk["wait_until"](lambda: path.read_text() in (text, text + "\n"), f"Xed {step}")
            print(f"Xed {step} — {text!r}, {source}", flush=True)

        try:
            desk["wait_until"](k.focused, "Фокус Xed")
            time.sleep(.65)
            apps["early_word"](k, verify)
            if not shell:
                k.type([38], [37])
                k.type([22])
                apps["interrupt_early"](k)
                verify("A08", "ghbdtn", "us")
        finally:
            k.x.XCloseDisplay(k.display)


def session():
    runtime = desk["ensure_desktop"](args.workspace)
    os.environ.update(NO_AT_BRIDGE="1", PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing")
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
    with ExitStack() as stack:
        shell = None
        if args.cinnamon:
            shell = stack.enter_context(desk["cinnamon_desktop"](runtime))
            parent_display = os.environ["DISPLAY"]
            os.environ.pop("DISPLAY")
            os.environ.update(GDK_BACKEND="wayland", WAYLAND_DISPLAY="wayland-0", XDG_SESSION_TYPE="wayland")
        else:
            for kind in ("session", "system"):
                stack.enter_context(desk["private_bus"](runtime, kind))
            os.environ.update(GDK_BACKEND="x11", XDG_SESSION_TYPE="x11")
        need(cli("status") == "Остановлен", "Профиль занят")
        for action, letter in zip("convert undo convert-selection expansion-add expansion-pick toggle-auto toggle-sound switch".split(),
                                  "jukaposl", strict=True):
            cli("put", "hotkeys", action, "<Control>" + letter)
        cli("set", "notifications", "false")
        for event in ("auto", "key", "undo", "convert", "expand", "ru", "en", "typo"):
            cli("set", "sound-" + event, "off")
        try:
            cli("start")
            command = [args.binary, "run", "--", "/usr/bin/python3", "-B", Path(__file__).resolve(),
                       args.binary, "--workspace", args.workspace, "--fixture"]
            if args.cinnamon:
                command.append("--cinnamon")
            sp.run(command, timeout=65, check=True)
            if args.cinnamon:
                os.environ["DISPLAY"] = parent_display
            xed(shell)
        finally:
            if cli("status") != "Остановлен":
                cli("stop")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--cinnamon", action="store_true")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--fixture", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        need(args.binary.is_absolute() and args.binary.is_file()
             and args.binary.with_name("liblayout_switcher.so").is_file(), "Нет бинарника или модуля GTK")
        if args.fixture:
            fixture()
        elif args.workspace:
            session()
        else:
            with tempfile.TemporaryDirectory(prefix="layout-options-") as root:
                desk["isolated"](Path(root).resolve(), args.binary, args.cinnamon, script=__file__, timeout=85)
    except (OSError, RuntimeError, sp.SubprocessError, KeyError, ValueError) as error:
        sys.exit(f"Проверка прервана — {error}")
