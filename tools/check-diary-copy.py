"""Контроль источника копии в GtkTextView без истории и глобальных обработчиков.

python3 -B tools/check-diary-copy.py /путь/к/layout-switcher [--cinnamon]
"""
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


def cli(*command, code=0):
    p = sp.run([args.binary, *command], capture_output=True, text=True, timeout=5)
    need(p.returncode == code, f"Команда {command} — код {p.returncode} вместо {code}")
    return p.stdout.removesuffix("\n")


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
    from gi.repository import Gdk, GLib, Gtk

    win = Gtk.Window(title="Sample editor")
    view = Gtk.TextView()
    win.add(view)
    win.set_default_size(420, 220)
    win.show_all()
    win.present()
    view.grab_focus()
    buf = view.get_buffer()
    board = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
    display = Gdk.Display.get_default()
    backend = display.__gtype__.name
    need(backend == ("GdkWaylandDisplay" if args.cinnamon else "GdkX11Display"), "Чужой дисплей")

    def settle(delay=.035):
        start = time.monotonic()
        while time.monotonic() - start < 5:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            if win.is_active() and view.has_focus() and time.monotonic() - start >= delay:
                return
            time.sleep(.01)
        raise RuntimeError("Нет фокуса тестового поля")

    def select(value):
        buf.set_text(value)
        buf.select_range(*buf.get_bounds())

    def key(letter, response=None, during=None):
        settle()
        seen, errors = [], []

        def respond():
            for dialog in Gtk.Window.list_toplevels():
                if not isinstance(dialog, Gtk.Dialog) or not dialog.is_active():
                    continue
                try:
                    need(os.environ["AGENT_WORKSPACE_ID"] == args.workspace
                         and dialog.get_transient_for() == win, "Чужой диалог")
                    need(not seen and response is not None, "Неожиданный диалог")
                    expected = "выделение" if letter == "d" else "копию"
                    need(dialog.get_title() == f"Добавить {expected} в дневник?", "Иной запрос")
                    seen.append(True)
                    if during:
                        during()
                    dialog.get_widget_for_response(response).clicked()
                except Exception as error:
                    errors.append(str(error))
                    if dialog.get_transient_for() == win:
                        dialog.response(Gtk.ResponseType.CANCEL)
            return True

        timer = GLib.timeout_add(25, respond)
        try:
            need(os.environ["AGENT_WORKSPACE_ID"] == args.workspace and win.is_active()
                 and view.has_focus(), "Изменился фокус окна")
            if letter == "copy":
                view.emit("copy-clipboard")
            else:
                event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
                event.window = view.get_window(Gtk.TextWindowType.TEXT)
                event.send_event = True
                event.keyval = Gdk.keyval_from_name(letter)
                event.hardware_keycode = {"b": 56, "c": 54, "d": 40}[letter]
                event.state = Gdk.ModifierType.CONTROL_MASK
                if letter != "c":
                    event.state |= Gdk.ModifierType.MOD1_MASK
                event.set_device(display.get_default_seat().get_keyboard())
                view.event(event)
            need(not errors and bool(seen) == (response is not None), f"Диалог {letter} — {errors}")
        finally:
            GLib.source_remove(timer)
        settle()

    def check(count, step):
        actual = json.loads(cli("diary", "status"))["entries"]
        need(actual == count, f"{step} — ожидалось {count} записей, получено {actual}")
        need(json.loads(cli("history", "status"))["entries"] == 0, "Использована история")

    accept, cancel = Gtk.ResponseType.ACCEPT, Gtk.ResponseType.CANCEL
    sample = "Вымышленная метка"
    settle()
    print(cli("--version"), backend, flush=True)
    select(sample)
    key("c")
    need(board.wait_for_text() == sample, "Ctrl+C не скопировал выделение")
    key("b")
    check(0, "выключено")
    cli("diary", "enable")
    cli("set", "diary-words", "2")
    need(cli("get", "diary-on-copy") == "false", "Нет отдельного согласия")
    key("b")
    check(0, "копия до включения")
    key("c")
    check(0, "только ручной режим")
    key("b", cancel)
    check(0, "отмена")
    key("c")
    key("b", accept)
    check(1, "явное добавление")
    need(cli("diary", "get", "1") == sample and board.wait_for_text() == sample
         and buf.get_has_selection(), "Перенос изменил буфер, выделение или данные")
    print("Явное добавление по Ctrl+Alt+B, отмена, независимость от истории", flush=True)

    def restart():
        cli("stop")
        need(cli("status") == "Остановлен", "Служба не остановилась")
        cli("start", "--headless")

    def protect():
        view.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        view.set_input_purpose(Gtk.InputPurpose.FREE_FORM)

    def reselect():
        buf.place_cursor(buf.get_end_iter())
        buf.select_range(*buf.get_bounds())

    def retag():
        buf.apply_tag(hidden, *buf.get_bounds())
        buf.remove_tag(hidden, *buf.get_bounds())

    hidden = buf.create_tag("hidden", invisible=True)
    for label, change in (
        ("временная защита", protect),
        ("изменение подсказок", lambda: (view.set_input_hints(Gtk.InputHints.NO_SPELLCHECK),
                                        view.set_input_hints(Gtk.InputHints.NONE))),
        ("только чтение", lambda: (view.set_editable(False), view.set_editable(True))),
        ("скрытие и возврат", retag),
        ("выделение заново", reselect),
        ("перезапуск службы", restart),
        ("отзыв и возврат", lambda: (cli("diary", "disable"), cli("diary", "enable"))),
    ):
        for letter in ("b", "d"):
            select(sample)
            if letter == "b":
                key("c")
            key(letter, accept, change)
            check(1, f"{letter} при подтверждении — {label}")
    for change in (restart, protect, reselect, retag):
        select(sample)
        key("c")
        change()
        key("b")
        check(1, "устаревшая копия до команды")
    print("Оба подтверждения отменяются при защите, перевыделении, отзыве и перезапуске", flush=True)

    def substitute():
        select("Проба первая")
        hook = view.connect("copy-clipboard", lambda _: select("Проба вторая"))
        try:
            key("c")
        finally:
            view.disconnect(hook)
        need(board.wait_for_text() == "Проба вторая", "GTK не обработал копирование")

    substitute()
    key("b")
    check(1, "подмена в ручном режиме при прежних границах выделения")

    for label, change in (
        ("подмена", lambda: board.set_text("Другая строка", -1)),
        ("другой владелец с тем же текстом", lambda: board.set_text(sample, -1)),
        ("сброс поля", lambda: select("Замена данных")),
        ("пауза и возврат", lambda: (cli("pause"), cli("resume"))),
    ):
        select(sample)
        key("c")
        key("b", accept, change)
        check(1, label + " при подтверждении")
    select(sample)
    key("c")
    board.set_text(sample, -1)
    key("b")
    check(1, "неизвестный владелец до команды")
    key("c")
    other = Gtk.TextBuffer()
    other.set_text(sample)
    other.select_range(*other.get_bounds())
    other.copy_clipboard(board)
    key("b")
    check(1, "другое поле GTK с тем же текстом")
    key("c")
    cli("diary", "disable")
    cli("diary", "enable")
    key("b")
    check(1, "повторное включение до команды")
    print("Подмена источника и выделения, пауза и повторное включение отменяют запрос", flush=True)

    def blocked_fields(count):
        for label in ("пароль", "pin", "адрес", "только чтение", "пауза", "all", "auto"):
            select("Запрещённая метка")
            if label == "пароль":
                view.set_input_purpose(Gtk.InputPurpose.PASSWORD)
            elif label == "pin":
                view.set_input_purpose(Gtk.InputPurpose.PIN)
            elif label == "адрес":
                view.set_input_purpose(Gtk.InputPurpose.EMAIL)
            elif label == "только чтение":
                view.set_editable(False)
            elif label == "пауза":
                cli("pause")
            else:
                cli("put", "exceptions", "title:Sample", label)
            key("c")
            view.set_input_purpose(Gtk.InputPurpose.FREE_FORM)
            view.set_editable(True)
            if label == "пауза":
                cli("resume")
            elif label in ("all", "auto"):
                cli("remove", "exceptions", "title:Sample")
            key("b")
            check(count, label)

    blocked_fields(1)
    cli("set", "diary-on-copy", "true")
    board.set_text("Посторонняя копия", -1)
    settle()
    check(1, "фоновая запись")
    for value in ("метка", "два\nслова", "два " + "а" * 1021):
        select(value)
        key("c")
        check(1, "порог и размер")
    select("Скрытая строка")
    buf.apply_tag(hidden, *buf.get_bounds())
    key("c")
    check(1, "скрытый текст")
    select("Разрешённая копия")
    buf.apply_tag(buf.create_tag("bold", weight=700), *buf.get_bounds())
    key("c")
    check(2, "разрешённый Ctrl+C")
    need("application/x-gtk-text-buffer-rich-text" in
         [t.name() for t in board.wait_for_targets()[1]], "Потерян формат GTK")
    select("Другая копия")
    key("copy")
    check(3, "сигнал copy-clipboard")
    need(board.wait_for_text() == "Другая копия", "Нарушена работа буфера")
    print("Ctrl+C и copy-clipboard после отдельного согласия, порог, размер и строки", flush=True)

    blocked_fields(3)

    def interrupt(_):
        cli("pause")
        cli("resume")

    # This normal signal handler runs before GTK's own copy, after the module
    # observed the initial state. A rapid resume must invalidate the old proof.
    hook = view.connect("copy-clipboard", interrupt)
    key("c")
    view.disconnect(hook)
    check(3, "пауза и возврат непосредственно во время копирования")
    substitute()
    check(3, "изменение текста при прежних границах выделения")
    hook = view.connect("copy-clipboard", lambda _: cli("set", "diary-on-copy", "false"))
    key("copy")
    view.disconnect(hook)
    check(3, "отзыв непосредственно во время копирования")
    cli("set", "diary-on-copy", "true")
    cli("diary", "disable")
    cli("diary", "enable")
    need(cli("get", "diary-on-copy") == "false", "Не сброшено разрешение")
    key("c")
    check(3, "отзыв согласия")
    rows = cli("diary", "list")
    need("Запрещённая" not in rows and "Посторонняя" not in rows
         and all(value in rows for value in (sample, "Разрешённая копия", "Другая копия")),
         "В дневнике неверные записи")
    print("Защита полей, пауза, исключения и отзыв разрешения проверены", flush=True)
    win.destroy()


def session():
    runtime = desk["ensure_desktop"](args.workspace)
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
        need(cli("status") == "Остановлен", "Профиль занят")
        cli("put", "hotkeys", "diary-clipboard", "<Control><Alt>b")
        cli("put", "hotkeys", "diary-add", "<Control><Alt>d")
        try:
            cli("start", "--headless")
            command = [args.binary, "run", "--", "/usr/bin/python3", "-B", Path(__file__).resolve(),
                       args.binary, "--workspace", args.workspace, "--fixture"]
            if args.cinnamon:
                command.append("--cinnamon")
            sp.run(command, timeout=60, check=True)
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
            with tempfile.TemporaryDirectory(prefix="layout-diary-") as root:
                desk["isolated"](Path(root).resolve(), args.binary, args.cinnamon, script=__file__, timeout=80)
    except (OSError, RuntimeError, sp.SubprocessError, KeyError, ValueError) as error:
        sys.exit(f"Проверка прервана — {error}")
