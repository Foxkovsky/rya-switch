"""№ 15. Прервать замену в GtkTextBuffer в начале, во время и в конце действия."""
import argparse
import ctypes as C
import os
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
import time
from contextlib import contextmanager


DESK = runpy.run_path(str(Path(__file__).with_name("check-editor.py")))
need = DESK["require"]
PAIRS = (("ghbdtn", "привет"), ("руддщ", "hello"))
CORE = ("control", "pause", "password", "window", "end-buffer", "end-selection", "delete-veto")
EXTRA = ("resume", "readonly", "cursor", "selection", "buffer", "edit", "locked",
         "manual", "undo", "paste", "end-window", "end-cursor", "end-disabled",
         "paste-veto", "paste-control", "crash", "restarted")


@contextmanager
def keyboard():
    if os.environ["GDK_BACKEND"] == "wayland":
        def activate(index):
            sp.run(["busctl", "--address=" + os.environ["DBUS_SESSION_BUS_ADDRESS"], "call",
                    "org.Cinnamon", "/org/Cinnamon", "org.Cinnamon", "ActivateInputSourceIndex",
                    "i", str(index)], check=True, timeout=3)
        yield activate, DESK["cinnamon_source"]
        return

    x = C.CDLL("libX11.so.6")
    x.XOpenDisplay.restype = C.c_void_p
    x.XkbGetState.argtypes = [C.c_void_p, C.c_uint, C.c_void_p]
    x.XkbLockGroup.argtypes = [C.c_void_p, C.c_uint, C.c_uint]
    x.XSync.argtypes = [C.c_void_p, C.c_int]
    x.XCloseDisplay.argtypes = [C.c_void_p]
    display = x.XOpenDisplay(None)
    need(display, "Нет дисплея Xvfb")

    def activate(index):
        need(x.XkbLockGroup(display, 256, index), "Ошибка выбора группы XKB")
        x.XSync(display, False)

    def source():
        state = C.create_string_buffer(64)
        need(x.XkbGetState(display, 256, state) == 0, "Ошибка чтения группы XKB")
        return ("us", "ru")[state.raw[0]]

    try:
        yield activate, source
    finally:
        x.XCloseDisplay(display)


def fixture(binary, workspace):
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gtk
    need(os.environ.get("LAYOUT_SWITCHER_PID") == str(os.getpid()), "Модуль не подключён")

    def settle(ready, delay=0):
        start = time.monotonic()
        while True:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            elapsed = time.monotonic() - start
            if elapsed >= delay and ready():
                return
            need(elapsed < 4, "Не подтверждён фокус или источник")
            time.sleep(.015)

    def text(buf):
        return buf.get_text(*buf.get_bounds(), True)

    def marks(buf):
        return tuple(buf.get_iter_at_mark(m).get_offset()
                     for m in (buf.get_insert(), buf.get_selection_bound()))

    def cli(*args):
        return sp.check_output([binary, *args], text=True, timeout=4).strip()

    def trial(reason, index, original, corrected):
        first, next_source = (("us", "ru"), ("ru", "us"))[index]
        main, other = Gtk.Window(title="Input"), Gtk.Window(title="Neighbour")
        view, adjacent = Gtk.TextView(), Gtk.TextView()
        main.add(view)
        other.add(adjacent)
        buf, second = view.get_buffer(), adjacent.get_buffer()
        main.show_all()
        main.present()
        view.grab_focus()

        def focused():
            return main.is_active() and view.has_focus()

        def press(name):
            need(os.environ.get("AGENT_WORKSPACE_ID") == workspace and focused(), "Чужой фокус")
            event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            event.window = view.get_window(Gtk.TextWindowType.TEXT)
            event.send_event = True
            event.keyval = Gdk.keyval_from_name(name)
            event.state = Gdk.ModifierType.CONTROL_MASK if len(name) == 1 else Gdk.ModifierType(0)
            event.set_device(Gdk.Display.get_default().get_default_seat().get_keyboard())
            view.event(event)
            settle(lambda: True, delay=.45)

        settle(focused)
        activate(index)
        settle(lambda: focused() and source() == first, delay=.5)
        buf.set_text(original)
        buf.place_cursor(buf.get_end_iter())
        second.set_text("untouched")
        if reason == "undo":
            press("space")
            original, first = corrected + " ", next_source
            need(text(buf) == original and source() == first, "Нечего отменять")
        paste = reason.startswith("paste")
        if reason == "manual" or paste:
            buf.select_range(*buf.get_bounds())
        if paste:
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text("replacement", -1)
        trace, deleted, failures = [], [], []
        probing_undo = False
        expected = original + "!" if reason == "edit" else original
        positions = marks(buf), marks(second)

        def move_focus():
            other.show_all()
            other.present()
            adjacent.grab_focus()
            settle(lambda: other.is_active() and adjacent.has_focus() and not focused())

        # begin-user-action runs synchronously inside Target::write,
        # after a decision and before gtk_text_buffer_delete. The editor's
        # key handler was attached at focus time. Our later handler marks
        # its return, so GTK's default insertion cannot satisfy the test.
        def interrupt(_):
            nonlocal positions
            if trace:
                return
            trace.append("begin")
            try:
                need(focused() and text(buf) == original and not deleted, "Позднее прерывание")
                if reason == "crash":
                    # Only the disposable service spawned by this fixture.
                    # No PID read from a file, socket or another application.
                    service.kill()
                    need(service.wait(timeout=3) == -9 and cli("status") == "Остановлен",
                         "Служба не остановилась внутри правки")
                elif reason in ("pause", "resume", "paste"):
                    need(cli("pause").startswith("Пауза") and cli("status").startswith("Пауза"),
                         "Пауза не подтверждена")
                    if reason == "resume":
                        need(cli("resume").startswith("Работает"), "Ошибка возобновления")
                elif reason in ("password", "undo"):
                    view.set_input_purpose(Gtk.InputPurpose.PASSWORD)
                    need(view.get_input_purpose() == Gtk.InputPurpose.PASSWORD, "Поле не защищено")
                elif reason == "readonly":
                    view.set_editable(False)
                elif reason in ("locked", "end-disabled"):
                    main.set_title("Locked")
                elif reason == "cursor":
                    buf.place_cursor(buf.get_start_iter())
                elif reason == "selection":
                    buf.select_range(*buf.get_bounds())
                elif reason == "manual":
                    buf.select_range(*reversed(buf.get_bounds()))
                elif reason == "buffer":
                    view.set_buffer(second)
                elif reason == "edit":
                    buf.insert(buf.get_end_iter(), "!")
                    buf.place_cursor(buf.get_iter_at_offset(len(original)))
                elif reason == "window":
                    move_focus()
                need(text(buf) == expected and not deleted, "Текст изменился до возврата из сигнала")
                positions = marks(buf), marks(second)
                trace.append(reason)
            except Exception as error:
                # Exceptions in GTK callbacks cannot propagate through the signal.
                failures.append(str(error))

        def finish(_):
            nonlocal positions
            trace.append("end")
            if not reason.startswith("end-") or len(trace) != 3:
                return
            try:
                committed = reason != "end-disabled"
                need(text(buf) == (corrected if committed else original), "Неожиданный текст до end")
                if reason in ("end-buffer", "end-disabled"):
                    view.set_buffer(second)
                    second.select_range(*second.get_bounds())
                elif reason == "end-selection":
                    buf.select_range(*buf.get_bounds())
                elif reason == "end-window":
                    move_focus()
                elif reason == "end-cursor":
                    buf.place_cursor(buf.get_start_iter())
                positions = marks(buf), marks(second)
            except Exception as error:
                failures.append(str(error))

        def after_module(*_):
            trace.append("returned")
            return probing_undo

        def deleting(_buffer, left, right):
            deleted.append((left.get_offset(), right.get_offset()))
            if reason in ("delete-veto", "paste-veto"):
                _buffer.stop_emission_by_name("delete-range")

        buf.connect("begin-user-action", interrupt)
        buf.connect("end-user-action", finish)
        buf.connect("delete-range", deleting)
        second.connect("changed", lambda *_: failures.append("Изменено соседнее поле"))
        view.connect("key-press-event", after_module)
        try:
            press("p" if paste else {"manual": "m", "undo": "u"}.get(reason, "space"))
            result, group = text(buf), source()
            if reason in ("control", "restarted"):
                ok = result == corrected + " " and group == next_source and deleted == [(0, len(original))]
                positions = (len(corrected) + 1,) * 2, positions[1]
            elif reason == "paste-control":
                ok = result == "replacement" and group == first and deleted == [(0, len(original))]
                positions = (len("replacement"),) * 2, positions[1]
            elif reason.startswith("end-") or reason.endswith("-veto"):
                committed = reason.startswith("end-") and reason != "end-disabled"
                attempted = reason != "end-disabled"
                ok = result == (corrected if committed else original) and group == first
                ok = ok and deleted == ([(0, len(original))] if attempted else []) and "returned" not in trace
            else:
                if reason in ("pause", "resume", "password", "locked", "crash"):
                    expected += " "
                    positions = (len(expected),) * 2, positions[1]
                ok = result == expected
                ok = ok and not deleted and group == first
            actual = marks(buf), marks(second)
            if actual != positions:
                failures.append(f"Курсор и выделение {actual}, ожидалось {positions}")
            if ok and reason == "end-cursor":
                # Recreate the exact cursor and trailing space that a stale
                # undo record would match. An unclaimed shortcut reaches us.
                buf.insert(buf.get_end_iter(), " ")
                buf.place_cursor(buf.get_end_iter())
                probing_undo = True
                press("u")
                if trace[-1] != "returned" or text(buf) != corrected + " " or source() != first:
                    failures.append("Сохранена отмена прерванной замены")
            ok = ok and not failures and trace[:3] == ["begin", reason, "end"] and text(second) == "untouched"
            print(os.environ["GDK_BACKEND"], reason, repr(original), "→", repr(result), group,
                  "удалено", deleted, "сигналы", trace, failures, "OK" if ok else "FAIL", flush=True)
            return ok
        finally:
            if reason in ("pause", "paste"):
                need(cli("resume").startswith("Работает"), "Ошибка возобновления")
            other.destroy()
            main.destroy()

    with keyboard() as (activate, source):
        passed = []
        for index, (before, after) in enumerate(PAIRS):
            for reason in (CORE + EXTRA if index == 0 else CORE):
                if reason != "crash":
                    passed.append(trial(reason, index, before, after))
                    continue
                need(cli("stop") == "Остановлен", "Не остановлен тестовый экземпляр")
                with sp.Popen([binary, "--serve-headless"]) as service:
                    try:
                        settle(lambda: cli("status").endswith(f"PID {service.pid}"))
                        passed.append(trial(reason, index, before, after))
                    finally:
                        if service.poll() is None:
                            service.kill()
                        service.wait(timeout=3)
                        cli("start", "--headless")
                need(cli("get", "notifications") == "false", "Сброс настроек после сбоя")
    # Report the full matrix before failing, even on a noisy nested desktop.
    Path("interruptions.result").write_text(f"{passed.count(False)} {len(passed)}")


def session(binary, workspace):
    def cli(*args):
        return sp.check_output([binary, *args], text=True, timeout=5).strip()

    need(cli("status") == "Остановлен", "Профиль занят")
    print(cli("--version"), flush=True)
    cli("set", "notifications", "false")
    cli("put", "exceptions", "title:Locked", "all")
    for action, letter in (("convert", "m"), ("undo", "u"), ("paste-plain", "p")):
        cli("put", "hotkeys", action, "<Control>" + letter)
    cli("start", "--headless")
    try:
        sp.run([binary, "run", "--", "/usr/bin/python3", "-B", Path(__file__).resolve(), binary,
                "--workspace", workspace, "--fixture"], check=True, timeout=55)
    finally:
        cli("stop")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--cinnamon", action="store_true", help="Вложенный Cinnamon Wayland без XWayland")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--fixture", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    need(binary.with_name("liblayout_switcher.so").is_file(), "Нет модуля GTK")
    if not args.workspace:
        with tempfile.TemporaryDirectory(prefix="layout-interruption-") as root:
            work = Path(root).resolve()
            DESK["isolated"](work, binary, args.cinnamon, script=__file__, timeout=65)
            failed, count = map(int, (work / "interruptions.result").read_text().split())
            need(count == len(PAIRS)*len(CORE) + len(EXTRA) and failed == 0,
                 f"Не пройдено {failed} из {count} проверок")
        return
    if args.fixture:
        # The parent validated the Xvfb desktop before removing DISPLAY
        # from a native Wayland client.
        need(os.environ.get("AGENT_WORKSPACE_ID") == args.workspace
             and Path(os.environ["XDG_RUNTIME_DIR"]).name == args.workspace, "Рабочий стол")
        return fixture(binary, args.workspace)
    runtime = DESK["ensure_desktop"](args.workspace)
    os.environ.update(GSETTINGS_BACKEND="memory", NO_AT_BRIDGE="1", PULSE_SERVER=f"unix:{runtime}/none",
                      PIPEWIRE_REMOTE="missing", PYTHONDONTWRITEBYTECODE="1")
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
    if args.cinnamon:
        with DESK["cinnamon_desktop"](runtime):
            del os.environ["DISPLAY"]
            os.environ.update(GDK_BACKEND="wayland", WAYLAND_DISPLAY="wayland-0", XDG_SESSION_TYPE="wayland")
            session(binary, args.workspace)
    else:
        with DESK["private_bus"](runtime, "session"), DESK["private_bus"](runtime, "system"):
            os.environ.update(GDK_BACKEND="x11", XDG_SESSION_TYPE="x11")
            session(binary, args.workspace)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError, ValueError, KeyError) as error:
        sys.exit(f"Проверка прервана. {error}")
