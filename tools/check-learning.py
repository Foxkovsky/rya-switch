"""C02. Undo and observe actual GTK learning prompts on a private AWL X11 desktop.
python3 -B tools/check-learning.py /absolute/path/to/layout-switcher
"""
import argparse
import itertools
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile

desk = runpy.run_path(str(Path(__file__).with_name("check-editor.py")))
need = desk["require"]
SHORT, WORD = "bv", "bvz"
PROMPT = "Оставлять это слово без исправлений?\nДа — <Control>y    Нет — <Control>r"
SAVED = "Правило сохранено"


def cli(*command, data=""):
    return sp.check_output([binary, *command], text=True, input=data, timeout=6).strip()


def two_letters():
    # The recognizer never changes two alphabetic characters without a rule.
    for source, alphabet in (("EN", "abcdefghijklmnopqrstuvwxyz"),
                             ("RU", "абвгдеёжзийклмнопрстуфхцчшщъыьэюя")):
        pairs = ["".join(pair) for pair in itertools.product(alphabet, repeat=2)]
        data = "".join(json.dumps(dict(id=w, typed=w, prefix="", layout=source)) + "\n" for w in pairs)
        rows = list(map(json.loads, cli("decide", "--batch", data=data).splitlines()))
        need(len(rows) == len(pairs) and all(not row["intervened"] and row["layout"] == source
             and row["id"] == row["text"] == word for word, row in zip(pairs, rows, strict=True)),
             "Вмешательство в двухбуквенное слово")
        print(f"C02 · {source}, все {len(rows)} пар строчных букв без автоматической замены", flush=True)


def fixture(workspace):
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, GObject, Gtk
    need(os.environ.get("LAYOUT_SWITCHER_PID") == str(os.getpid()), "Модуль GTK")
    window = Gtk.Window(title="Layout learning fixture")
    view = Gtk.TextView()
    window.add(view)
    window.set_default_size(620, 280)
    window.show_all()
    window.present()
    view.grab_focus()
    buf = view.get_buffer()
    shown = []

    def focus():
        def ready():
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            return window.is_active() and view.has_focus()
        desk["wait_until"](ready, "Фокус тестового поля")
        need(os.environ.get("AGENT_WORKSPACE_ID") == workspace, "Рабочий стол")

    def mapped(widget):
        if isinstance(widget, Gtk.Label) and isinstance(widget.get_parent(), Gtk.Popover):
            if widget.get_parent().get_relative_to() == view:
                shown.append(widget.get_text())
        return True

    def key(name, message=None):
        focus()
        shown.clear()
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.window = view.get_window(Gtk.TextWindowType.TEXT)
        event.send_event = True
        event.keyval = Gdk.keyval_from_name(name)
        event.state = Gdk.ModifierType.CONTROL_MASK if len(name) == 1 else Gdk.ModifierType(0)
        event.set_device(Gdk.Display.get_default().get_default_seat().get_keyboard())
        view.event(event)
        focus()
        need(shown == ([message] if message else []), f"Подсказка при {name}, получено {shown!r}")

    def check(word):
        need(buf.get_text(*buf.get_bounds(), True) == word + " " and not buf.get_has_selection()
             and buf.get_iter_at_mark(buf.get_insert()).get_offset() == len(word) + 1,
             "Слово, пробел и позиция курсора " + word)

    def rules(expected):
        need(json.loads(cli("list", "rules")) == expected, "Список правил изменился")

    def boundary(word, expected):
        focus()
        buf.set_text(word)
        key("space")
        check(expected)

    def undo(prompt=False):
        boundary(WORD, "имя")
        key("u", PROMPT if prompt else None)
        check(WORD)
        rules({})

    def vote(accept, saved=False):
        key("y" if accept else "r", SAVED if saved else None)
        check(WORD)
        rules({WORD: "keep"} if saved else {})

    def remove():
        boundary(WORD, WORD)
        cli("remove", "rules", WORD)
        rules({})
        boundary(WORD, "имя")

    focus()
    hook = GObject.add_emission_hook(Gtk.Widget, "map", mapped)
    try:
        need(cli("get", "learning") == "false", "Обучение должно требовать включения")
        cli("set", "learning-count", "2")
        need(cli("get", "learning-count") == "2", "Начальный порог")
        undo()
        undo()
        vote(True)
        print("C02 · обучение выключено, две отмены без предложения и нового правила", flush=True)
        cli("set", "learning", "true")
        for _ in range(2):
            boundary(SHORT, SHORT)
        rules({})
        # A forced two-letter substitution is already covered by an explicit
        # rule. This checks coexistence, not the length guard in isolation.
        cli("put", "rules", SHORT, "switch")
        for _ in range(2):
            boundary(SHORT, "им")
            key("u")
            check(SHORT)
        key("y")
        rules({SHORT: "switch"})
        cli("remove", "rules", SHORT)
        boundary(SHORT, SHORT)
        print("C02 · bv без правки, switch → им, две отмены без предложения и перезаписи явного правила",
              flush=True)

        undo()
        vote(True)  # early consent cannot create a rule
        undo()
        undo(prompt=True)
        vote(False)
        undo()
        undo(prompt=True)
        vote(True, saved=True)
        remove()
        print("C02 · bvz → имя, порог 2, досрочное согласие отклонено, отказ, согласие, keep и удаление",
              flush=True)

        cli("set", "learning-count", "3")
        need(cli("get", "learning-count") == "3", "Изменение порога")
        undo()
        undo()
        undo(prompt=True)
        vote(True, saved=True)
        remove()
        print("C02 · порог 3, предложение GTK только при третьей отмене, после удаления снова имя", flush=True)
    finally:
        GObject.remove_emission_hook(Gtk.Widget, "map", hook)
        window.destroy()


def probe(workspace):
    runtime = desk["ensure_desktop"](workspace)
    os.environ.update(GDK_BACKEND="x11", XDG_SESSION_TYPE="x11", NO_AT_BRIDGE="1",
                      GSETTINGS_BACKEND="memory", GIO_USE_VFS="local", PULSE_SERVER=f"unix:{runtime}/none",
                      PIPEWIRE_REMOTE="missing")
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True, timeout=4)
    with desk["private_bus"](runtime, "session"), desk["private_bus"](runtime, "system"):
        need(cli("status") == "Остановлен", "Нужен новый профиль")
        print(cli("--version"), "X11 · GtkTextView", flush=True)
        two_letters()
        for action, letter in (("undo", "u"), ("accept-rule", "y"), ("reject-rule", "r")):
            cli("put", "hotkeys", action, "<Control>" + letter)
        with desk["process"]([binary, "--serve-headless"]) as service:
            desk["wait_until"](lambda: f"PID {service.pid}" in cli("status"), "Запуск службы")
            sp.run([binary, "run", "--", "/usr/bin/python3", "-B", Path(__file__).resolve(), binary,
                    "--workspace", workspace, "--fixture"], check=True, timeout=30)
            cli("stop")
            need(service.wait(timeout=4) == 0, "Остановка службы")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--fixture", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    if args.fixture:
        desk["ensure_desktop"](args.workspace)
        fixture(args.workspace)
    elif args.workspace:
        probe(args.workspace)
    else:
        with tempfile.TemporaryDirectory(prefix="layout-learning-") as tmp:
            desk["isolated"](Path(tmp).resolve(), binary, False, script=__file__, timeout=48)
