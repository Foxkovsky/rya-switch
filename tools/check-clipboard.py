"""№ 19. Изолированный GtkTextView, буфер обмена и явная история на X11 или Cinnamon Wayland."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
import time


X = runpy.run_path(str(Path(__file__).with_name("check-editor.py")))
need = X["require"]


def cli(binary, *args, data="", ok=True, env=None):
    p = sp.run([binary, *args], input=data, capture_output=True, text=True, timeout=5, env=env)
    need((p.returncode == 0) == ok, "Ошибка команды " + " ".join(args))
    return p.stdout.removesuffix("\n")


def fixture(binary, workspace):
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GdkPixbuf, GLib, Gtk
    need(os.environ.get("LAYOUT_SWITCHER_PID") == str(os.getpid()), "Нет модуля GTK")
    mode = os.environ["GDK_BACKEND"]
    win = Gtk.Window(title="Sample editor")
    view = Gtk.TextView()
    win.add(view)
    win.set_default_size(360, 240)
    win.show_all()
    win.present()
    view.grab_focus()
    buf = view.get_buffer()
    board = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)

    def settle(delay=.04):
        start = time.monotonic()
        while True:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            elapsed = time.monotonic() - start
            if win.is_active() and view.has_focus() and elapsed >= delay:
                return
            need(elapsed < 4, "Фокус не вернулся в GtkTextView")
            time.sleep(.01)

    def walk(widget):
        yield widget
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                yield from walk(child)

    def key(letter, *responses):
        settle()
        pending, errors = list(responses), []

        def respond():
            dialogs = [d for d in Gtk.Window.list_toplevels()
                       if isinstance(d, Gtk.Dialog) and d.get_visible() and d.is_active()]
            if not dialogs:
                return True
            dialog = dialogs[0]
            try:
                need(os.environ["AGENT_WORKSPACE_ID"] == workspace
                     and dialog.get_transient_for() == win, "Чужой диалог")
                need(pending, "Неожиданный диалог " + dialog.get_title())
                title, response, select = pending.pop(0)
                need(dialog.get_title() == title, "Иное окно")
                if select:
                    select(list(walk(dialog)))
                dialog.get_widget_for_response(response).clicked()
            except Exception as error:
                errors.append(str(error))
                if dialog.get_transient_for() == win:
                    dialog.response(Gtk.ResponseType.CANCEL)
            return True

        # Modal dialogs run a nested GTK loop. Observe only this process.
        timer = GLib.timeout_add(25, respond)
        try:
            need(os.environ.get("AGENT_WORKSPACE_ID") == workspace
                 and win.is_active() and view.has_focus(), "Чужое поле")
            event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            event.window = view.get_window(Gtk.TextWindowType.TEXT)
            event.send_event = True
            event.keyval = Gdk.keyval_from_name(letter)
            event.state = (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK
                           if letter != "space" else Gdk.ModifierType(0))
            event.set_device(Gdk.Display.get_default().get_default_seat().get_keyboard())
            view.event(event)
            need(not errors and not pending, f"Клавиша {letter}, диалог. {errors or len(pending)}")
        finally:
            GLib.source_remove(timer)
        settle()

    def text():
        return buf.get_text(*buf.get_bounds(), True)

    def select(value):
        buf.set_text(value)
        buf.select_range(*buf.get_bounds())

    def status():
        return json.loads(cli(binary, "history", "status"))["entries"]

    def inspect_preview(expected):
        def check(widgets):
            need(expected in [w.get_text() for w in widgets if isinstance(w, Gtk.Label)],
                 "Неверный результат в окне")
        return "Результат преобразования", Gtk.ResponseType.CANCEL, check

    def choose(i):
        def check(widgets):
            [box] = [w for w in widgets if isinstance(w, Gtk.ListBox)]
            need(len(box.get_children()) == 30, "Неверный размер списка")
            box.select_row(box.get_row_at_index(i))
        return "История буфера", Gtk.ResponseType.ACCEPT, check

    accept, cancel = Gtk.ResponseType.ACCEPT, Gtk.ResponseType.CANCEL
    add, pick = "Добавить выделение в историю?", "История буфера"
    settle()
    select("пример")
    image = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 2, 1)
    image.fill(0x55AA33FF)
    for kind in ("empty", "image"):
        if kind == "image":
            board.set_image(image)
        else:
            board.clear()
        for letter in "jkp":
            key(letter)
            data = board.wait_for_image()
            need(text() == "пример" and buf.get_has_selection() and board.wait_for_text() is None,
                 f"{kind} / {letter} — изменены текст или выделение")
            need(data is None if kind == "empty" else data is not None
                 and data.get_pixels()[:3] == image.get_pixels()[:3], "Потеря формата")

    for setting in ("false", "true"):
        cli(binary, "set", "clipboard-preview", setting)
        for letter, expected in (("j", "her"), ("k", "ruk")):
            board.set_text("рук", -1)
            key(letter, *([inspect_preview(expected)] if setting == "true" else []))
            need(board.wait_for_text() == expected and text() == "пример", "Преобразование")
    board.set_text("текст", -1)
    key("p")
    need(text() == "текст" and board.wait_for_text() == "текст", "Вставка")
    buf.set_text("ghbdtn")
    key("space")
    need(text() == "привет " and board.wait_for_text() == "текст", "Автоматическая замена")
    key("u")
    need(text() == "ghbdtn " and board.wait_for_text() == "текст", "Отмена")
    print(mode, "— пустой буфер, изображение, обе команды, показ, вставка, замена и отмена", flush=True)

    def diary_count():
        return json.loads(cli(binary, "diary", "status"))["entries"]

    diary = "Добавить выделение в дневник?"
    sample = "Вымышленная метка"
    select(sample)
    key("d")
    need(diary_count() == 0, "Дневник не отключён по умолчанию")
    cli(binary, "diary", "enable")
    cli(binary, "set", "diary-words", "2")
    select("метка")
    key("d")
    need(diary_count() == 0, "Порог слов дневника")
    select(sample)
    cli(binary, "history", "enable")
    board.set_text("рук", -1)
    for feature in ("password", "pin", "pause", "excluded"):
        if feature == "password":
            view.set_input_purpose(Gtk.InputPurpose.PASSWORD)
        elif feature == "pin":
            view.set_input_purpose(Gtk.InputPurpose.PIN)
        elif feature == "pause":
            cli(binary, "pause")
        else:
            cli(binary, "put", "exceptions", "title:Sample", "all")
        for letter in "jkphid":
            key(letter)
        need(board.wait_for_text() == "рук" and text() == sample and status() == 0
             and diary_count() == 0,
             "Нарушена защита " + feature)
        view.set_input_purpose(Gtk.InputPurpose.FREE_FORM)
        if feature == "pause":
            cli(binary, "resume")
        elif feature == "excluded":
            cli(binary, "remove", "exceptions", "title:Sample")
    key("d", (diary, cancel, None))
    need(diary_count() == 0, "Запись попала в дневник при отмене")
    key("d", (diary, accept, None))
    need(diary_count() == 1 and cli(binary, "diary", "get", "1") == sample
         and status() == 0 and board.wait_for_text() == "рук", "Явное добавление в дневник")
    select("Повтор первого окна")
    key("d", (diary, accept, None))
    first = win, view, buf
    win, view = Gtk.Window(title="Secondary editor"), Gtk.TextView()
    win.add(view)
    win.set_default_size(360, 240)
    win.show_all()
    win.present()
    view.grab_focus()
    buf = view.get_buffer()
    settle()
    select("Второе окно")
    key("d", (diary, accept, None))
    win.destroy()
    win, view, buf = first
    win.present()
    view.grab_focus()
    settle()
    entries = cli(binary, "diary", "list")
    rows = [line.split(maxsplit=5) for line in entries.splitlines()]
    need(len(rows) == 3 and all(len(row) == 6 for row in rows)
         and [row[5] for row in rows] == ["Второе окно", "Повтор первого окна", sample]
         and rows[0][4] != rows[1][4] == rows[2][4]
         and len({row[3] for row in rows}) == 1
         and "Secondary editor" not in entries and "Sample editor" not in entries,
         "Группы дневника по окнам")
    cli(binary, "diary", "disable")
    key("d")
    need(diary_count() == 3, "Пополнение после отключения дневника")
    print(mode, "— дневник, порог, защита, подтверждение, две группы окон и отключение", flush=True)

    select("метка")
    key("h", (add, cancel, None))
    need(status() == 0, "Отмена добавления")
    key("h", (add, accept, None))
    need(status() == 1 and cli(binary, "history", "get", "1") == "метка"
         and board.wait_for_text() == "рук", "Явное добавление")
    key("h", (add, accept, lambda _: view.set_input_purpose(Gtk.InputPurpose.PASSWORD)))
    view.set_input_purpose(Gtk.InputPurpose.FREE_FORM)
    need(status() == 1, "Поле стало защищённым во время подтверждения")
    print(mode, "— защита поля, пауза, исключение, подтверждение добавления", flush=True)

    def busy_store():
        lock = Path(os.environ["XDG_CONFIG_HOME"]) / "layout-switcher/config.lock"
        hold = ("import fcntl,sys,time; f=open(sys.argv[1],'rb'); "
                "fcntl.flock(f,fcntl.LOCK_EX); print('ready',flush=True); time.sleep(1)")
        with sp.Popen([sys.executable, "-B", "-c", hold, lock], stdout=sp.PIPE) as writer:
            need(writer.stdout.readline() == b"ready\n", "Не занят config.lock")
            with sp.Popen([binary, "history", "status"], stdout=sp.PIPE) as reader:
                key("i")
                key("h", (add, accept, None))
                need(writer.poll() is None and reader.poll() is None, "GTK ждёт файл или CLI не ждёт")
                reply, _ = reader.communicate(timeout=3)
                need(reader.returncode == 0 and json.loads(reply)["entries"] == 30,
                     "CLI не продолжил чтение")
        need(cli(binary, "history", "get", "1") == "строка 30", "Изменение под блокировкой")

    for persist in ("false", "true"):
        cli(binary, "set", "history-persist", persist)
        for i in range(31):
            cli(binary, "history", "add", data=f"строка {i}")
        need(status() == 30 and cli(binary, "history", "get", "30") == "строка 1",
             "Порядок записей")
        if persist == "true":
            busy_store()
        key("i", (pick, cancel, None))
        need(board.wait_for_text() == "рук", "Отмена выбора")
        key("i", choose(1))
        need(board.wait_for_text() == "строка 29" and text() == "метка", "Копирование выбора")
        board.set_text("рук", -1)
        # A duplicate keeps the first row identical while changing the list.
        key("i", (pick, accept, lambda _: cli(binary, "history", "add", data="строка 30")))
        need(board.wait_for_text() == "рук", "Скопирована устаревшая запись")
        key("i", (pick, 1, None), ("Очистка истории", cancel, None))
        need(status() == 30, "Отмена очистки")
        key("i", (pick, 1, None), ("Очистка истории", accept,
                                   lambda _: cli(binary, "history", "add", data="после запроса")))
        need(cli(binary, "history", "get", "1") == "после запроса", "Очистка устаревшего списка")
        key("i", (pick, 1, None), ("Очистка истории", accept, None))
        need(status() == 0 and board.wait_for_text() == "рук", "Очистка")
    need(diary_count() == 3, "Дневник изменился после очистки истории")
    print(mode, "— 30 из 31, выбор, копирование и очистка в памяти и на диске", flush=True)
    win.destroy()


def session(binary, workspace):
    need(cli(binary, "status") == "Остановлен", "Профиль занят")
    print(cli(binary, "--version"), flush=True)
    for name in ("history", "history-persist", "clipboard-preview", "diary"):
        need(cli(binary, "get", name) == "false", "Неверное начальное состояние " + name)
    # The windowed and headless services have separate IPC dispatchers.
    cli(binary, "start")
    try:
        cli(binary, "history", "enable")
        cli(binary, "history", "add", data="запись сеанса")
        need(cli(binary, "history", "get", "1") == "запись сеанса", "История в обычном режиме")
        cli(binary, "history", "disable")
        cli(binary, "history", "enable")
        cli(binary, "history", "get", "1", ok=False)
        cli(binary, "history", "disable")
        print("Оконный режим — выдача и сброс истории сеанса", flush=True)
    finally:
        cli(binary, "stop")
    for action, letter in zip("copy-convert copy-translit paste-plain history-add history-pick undo diary-add".split(),
                              "jkphiud", strict=True):
        cli(binary, "put", "hotkeys", action, "<Control><Alt>" + letter)
    cli(binary, "start", "--headless")
    try:
        sp.run([binary, "run", "--", "/usr/bin/python3", "-B", Path(__file__).resolve(), binary,
                "--workspace", workspace, "--fixture"], check=True, timeout=60)
        cli(binary, "set", "history-persist", "false")
        cli(binary, "history", "add", data="временная строка")
        cli(binary, "history", "enable")
        cli(binary, "history", "add", data="a" * 4096, ok=False)
        cli(binary, "history", "add", data="a" * 4095)
        need(cli(binary, "history", "get", "1") == "a" * 4095, "Граница размера записи")
        cli(binary, "pause")
        cli(binary, "history", "add", data="пауза", ok=False)
        cli(binary, "history", "get", "2", ok=False)
        cli(binary, "resume")
        other = dict(os.environ, XDG_CONFIG_HOME=str(Path.cwd() / "other"))
        cli(binary, "history", "enable", env=other)
        cli(binary, "history", "get", "1", env=other, ok=False)
        need(cli(binary, "history", "get", "2") == "временная строка", "Потеря записи")
        need(not (Path(os.environ["XDG_CONFIG_HOME"]) / "layout-switcher/records/history.bin").exists(),
             "Временная запись оказалась на диске")
        for action in ("doctor", "config", "status"):
            need("временная строка" not in cli(binary, action), "Запись попала в диагностику")
        cli(binary, "history", "disable")
        cli(binary, "history", "enable")
        cli(binary, "history", "get", "1", ok=False)
        cli(binary, "history", "add", data="временная строка")
        cli(binary, "stop")
        cli(binary, "start", "--headless")
        cli(binary, "history", "get", "1", ok=False)
        cli(binary, "set", "history-persist", "true")
        cli(binary, "history", "add", data="сохранённая строка")
        cli(binary, "stop")
        cli(binary, "start", "--headless")
        need(cli(binary, "history", "get", "1") == "сохранённая строка", "Потеря записи")
        cli(binary, "history", "clear")
        print("Сброс при выключении, перезапуск, сохранение по отдельному разрешению", flush=True)
    finally:
        if cli(binary, "status") != "Остановлен":
            cli(binary, "stop")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--cinnamon", action="store_true")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--fixture", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    need(binary.with_name("liblayout_switcher.so").is_file(), "Нет модуля GTK")
    if not args.workspace:
        with tempfile.TemporaryDirectory(prefix="layout-clipboard-") as root:
            X["isolated"](Path(root).resolve(), binary, args.cinnamon, script=__file__, timeout=85)
        return
    if args.fixture:
        need(os.environ.get("AGENT_WORKSPACE_ID") == args.workspace
             and Path(os.environ["XDG_RUNTIME_DIR"]).name == args.workspace, "Рабочий стол")
        return fixture(binary, args.workspace)
    runtime = X["ensure_desktop"](args.workspace)
    os.environ.update(GSETTINGS_BACKEND="memory", NO_AT_BRIDGE="1", PULSE_SERVER=f"unix:{runtime}/none",
                      PIPEWIRE_REMOTE="missing", PYTHONDONTWRITEBYTECODE="1")
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
    if args.cinnamon:
        with X["cinnamon_desktop"](runtime):
            del os.environ["DISPLAY"]
            os.environ.update(GDK_BACKEND="wayland", WAYLAND_DISPLAY="wayland-0", XDG_SESSION_TYPE="wayland")
            session(binary, args.workspace)
    else:
        with X["private_bus"](runtime, "session"), X["private_bus"](runtime, "system"):
            os.environ.update(GDK_BACKEND="x11", XDG_SESSION_TYPE="x11")
            session(binary, args.workspace)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError, ValueError, KeyError) as error:
        sys.exit(f"Проверка прервана. {error}")
