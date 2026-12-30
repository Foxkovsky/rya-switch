"""Single-line GTK tests with isolated profiles and synthetic input."""
import argparse
import os
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
import time

desk = runpy.run_path(str(Path(__file__).with_name("check-editor.py")))
need = desk["require"]


def cli(*cmd):
    return sp.check_output([binary, *cmd], text=True, timeout=5).strip()


def fixture():
    need(os.getenv("LAYOUT_SWITCHER_PID") == str(os.getpid())
         and os.getenv("AGENT_WORKSPACE_ID") == args.workspace
         and (Path(os.environ["XDG_RUNTIME_DIR"]) / "control.sock").is_socket(), "Unexpected session")
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gtk
    window = Gtk.Window(title="Sample entry")
    entry = Gtk.Entry()
    window.add(entry)
    window.show_all()
    entry.grab_focus()

    def settle(delay):
        deadline = time.monotonic() + delay
        while time.monotonic() < deadline:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            time.sleep(.01)
        need(window.is_active() and entry.has_focus(), "Unexpected focus")

    def press(name):
        settle(.03)
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.window = entry.get_window()
        event.send_event = True
        event.keyval = Gdk.keyval_from_name(name)
        event.state = Gdk.ModifierType.CONTROL_MASK if len(name) == 1 else Gdk.ModifierType(0)
        event.set_device(Gdk.Display.get_default().get_default_seat().get_keyboard())
        entry.event(event)
        settle(.25)

    def word(before, after):
        entry.set_text(before)
        entry.set_position(-1)
        press("space")
        need(entry.get_text() == after and entry.get_position() == len(after), f"Unexpected word or cursor {entry.get_text()} {entry.get_position()} {after}")

    settle(1)
    word("ghbdtn", "ghbdtn ")
    word("f nen", "f nen ")
    cli("set", "single-line", "true")
    for before, after in (("f nen", "а тут"), ("🙂 привет b nen", "🙂 привет и тут")):
        word(before, after + " ")
        desk["wait_until"](lambda: " · RU · " in cli("status"), "Pair layout")
        press("u")
        need(entry.get_text() == before + " " and entry.get_position() == len(before) + 1,
             "Undo must restore the whole pair")
        desk["wait_until"](lambda: " · EN · " in cli("status"), "Pair undo layout")
    for before in ("f", "nen", "git f nen", "function f nen", "f  nen", "f nen.py"):
        word(before, before + " ")
    cli("put", "rules", "nen", "keep")
    word("f nen", "f nen ")
    cli("remove", "rules", "nen")
    cli("set", "auto", "false")
    word("f nen", "f nen ")
    entry.set_text("f ghbdtn")
    entry.set_position(-1)
    press("m")
    need(entry.get_text() == "f привет", "Manual conversion must touch only the last word")
    press("u")
    need(entry.get_text() == "f ghbdtn", "Manual undo")
    cli("set", "auto", "true")
    for before, after in [("ghbdtn", "привет"), ("руддщ", "hello")]:
        word("🙂 " + before, "🙂 " + after + " ")
        press("u")
        need(entry.get_text() == "🙂 " + before + " ", "Undo")
    entry.set_text("один ghbdtn два")
    entry.select_region(11, 5)
    press("m")
    need(entry.get_text() == "один привет два" and entry.get_selection_bounds() == (5, 11), "Selection")
    press("u")
    need(entry.get_text() == "один ghbdtn два" and entry.get_position() == 5, "Reverse selection")
    entry.set_visibility(False)
    word("ghbdtn", "ghbdtn ")
    word("f nen", "f nen ")
    entry.set_visibility(True)
    for purpose in (Gtk.InputPurpose.PASSWORD, Gtk.InputPurpose.PIN, Gtk.InputPurpose.EMAIL):
        entry.set_input_purpose(purpose)
        word("ghbdtn", "ghbdtn ")
    entry.set_input_purpose(Gtk.InputPurpose.FREE_FORM)
    entry.set_input_hints(Gtk.InputHints.NO_SPELLCHECK)
    word("ghbdtn", "ghbdtn ")
    entry.set_input_hints(Gtk.InputHints.NONE)
    cli("pause")
    word("ghbdtn", "ghbdtn ")
    word("f nen", "f nen ")
    cli("resume")
    cli("put", "exceptions", "title:Sample", "all")
    word("ghbdtn", "ghbdtn ")
    word("f nen", "f nen ")
    cli("remove", "exceptions", "title:Sample")
    word("ghbdtn", "привет ")
    entry.set_position(1)
    press("u")
    need(entry.get_text() == "привет ", "Stale undo")
    entry.set_max_length(13)
    word("ghbdtn", "ghbdtn ")
    entry.set_max_length(14)
    word("ghbdtn", "привет ")
    press("u")
    need(entry.get_text() == "ghbdtn ", "Undo at field limit")
    entry.set_max_length(0)
    entry.set_text("ghbdtn")
    entry.set_position(-1)
    veto = entry.connect("delete-text", lambda w, *_: w.stop_emission_by_name("delete-text"))
    press("space")
    entry.disconnect(veto)
    need(entry.get_text() == "ghbdtn ", "Custom validator")
    backup = entry.get_buffer()
    second = Gtk.EntryBuffer.new("target", -1)
    entry.set_text("ghbdtn")
    entry.set_position(-1)
    def replace_buffer(w):
        if w.get_buffer() == backup:
            w.set_buffer(second)
    observer = entry.connect("changed", replace_buffer)
    press("space")
    entry.disconnect(observer)
    need(entry.get_text() == "target" and backup.get_text() == "ghbdtn", "Unexpected input in either buffer")
    cli("set", "single-line", "false")
    word("ghbdtn", "ghbdtn ")
    window.destroy()
    print("GtkEntry — оба направления, контекст, ручная правка, выделение, отмена, "
          "скрытое поле, PASSWORD, PIN, EMAIL, NO_SPELLCHECK, пауза, исключения")


def session():
    cli("put", "hotkeys", "convert", "<Control>m")
    cli("put", "hotkeys", "undo", "<Control>u")
    cli("start", "--headless")
    try:
        sp.run([binary, "run", "--", "/usr/bin/python3", "-B", Path(__file__).resolve(), binary,
                "--workspace", args.workspace, "--fixture"], check=True, timeout=30)
    finally:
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
        with tempfile.TemporaryDirectory(prefix="layout-entry-") as root:
            desk["isolated"](Path(root).resolve(), binary, args.cinnamon, script=__file__, timeout=48)
    elif args.fixture:
        fixture()
    else:
        runtime = desk["ensure_desktop"](args.workspace)
        sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
        if args.cinnamon:
            with desk["cinnamon_desktop"](runtime):
                del os.environ["DISPLAY"]
                os.environ.update(GDK_BACKEND="wayland", WAYLAND_DISPLAY="wayland-0", XDG_SESSION_TYPE="wayland")
                session()
        else:
            os.environ.update(GDK_BACKEND="x11", XDG_SESSION_TYPE="x11")
            with desk["private_bus"](runtime, "session"), desk["private_bus"](runtime, "system"):
                session()
