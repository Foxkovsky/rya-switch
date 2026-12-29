"""X11. Writer → вставка без оформления в GtkTextView → обычная вставка в Writer."""
import argparse
import ctypes as C
import os
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
import time
from types import SimpleNamespace
from xml.etree import ElementTree as ET
import zipfile


APPS = runpy.run_path(str(Path(__file__).with_name("check-apps.py")))
X = APPS["X"]
need, wait = X["require"], X["wait_until"]
TEXT = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
STYLE = "urn:oasis:names:tc:opendocument:xmlns:style:1.0"
FO = "urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"


def document():
    command, path = APPS["command"]("writer", "x11")
    # Keep an ordinary character on each side so the paste target isn't bold.
    source = path.rename("blank.odt")
    with zipfile.ZipFile(source) as blank, zipfile.ZipFile(path, "x") as doc:
        for name in blank.namelist():
            content = blank.read(name)
            if name == "content.xml":
                content = content.decode().replace("<office:body>", f"""
                  <office:automatic-styles xmlns:style="{STYLE}" xmlns:fo="{FO}">
                    <style:style style:name="B" style:family="text">
                      <style:text-properties fo:font-weight="bold"/>
                    </style:style>
                  </office:automatic-styles><office:body>""").replace(
                    "<text:p/>", '<text:p>A <text:span text:style-name="B">рук</text:span> B:</text:p>')
            doc.writestr(name, content)
    return command, path


def verify_document(path):
    with zipfile.ZipFile(path) as doc:
        root = ET.fromstring(doc.read("content.xml"))
    weights = set()
    for style in root.iter(f"{{{STYLE}}}style"):
        prop = style.find(f"{{{STYLE}}}text-properties")
        if prop is not None and prop.get(f"{{{FO}}}font-weight") == "bold":
            weights.add(style.get(f"{{{STYLE}}}name"))
    [p] = root.iter(f"{{{TEXT}}}p")
    # Writer can insert a separator after the colon on a normal Ctrl+V.
    need("".join(p.itertext()) in ("A рук B:рук", "A рук B: рук"), "Неверный текст после вставки")
    bold = ["".join(t.itertext()) for t in p.iter(f"{{{TEXT}}}span")
            if t.get(f"{{{TEXT}}}style-name") in weights]
    need(bold == ["рук", "рук"], f"Оформление ODT после Ctrl+V — {bold}")
    print("Writer — в сохранённом ODT обе копии «рук» полужирные", flush=True)


def clipboard(keyboard):
    def read(target):
        return sp.check_output(["xclip", "-selection", "clipboard", "-o", "-target", target], timeout=4)
    need(read("UTF8_STRING").decode() == "рук", "Неверный текст в буфере")
    # Writer generates HTML on request. The header may gain CSS for
    # hyperlinks after the first request, even with no edits.
    body = read("text/html").partition(b"<body")[2]
    need("<b>рук</b>".encode() in body, "Нет полужирного фрагмента HTML")
    keyboard.x.XInternAtom.argtypes = [C.c_void_p, C.c_char_p, C.c_int]
    keyboard.x.XInternAtom.restype = C.c_ulong
    keyboard.x.XGetSelectionOwner.argtypes = [C.c_void_p, C.c_ulong]
    keyboard.x.XGetSelectionOwner.restype = C.c_ulong
    atom = keyboard.x.XInternAtom(keyboard.display, b"CLIPBOARD", 0)
    owner = keyboard.x.XGetSelectionOwner(keyboard.display, atom)
    need(owner, "Нет владельца буфера")
    return owner, body


def fixture(workspace):
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
    need(os.environ.get("LAYOUT_SWITCHER_PID") == str(os.getpid()), "Нет подключения")
    window = Gtk.Window(title="layout-test · GTK 3")
    view = Gtk.TextView()
    window.add(view)
    window.set_default_size(360, 170)
    window.show_all()
    view.grab_focus()
    b = view.get_buffer()
    keyboard = APPS["Keyboard"](SimpleNamespace(pid=os.getpid()), None, None)

    def settle(ready):
        end = time.monotonic() + 4
        while True:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            if ready():
                return
            need(time.monotonic() < end, "Нет фокуса или ожидаемого текста GTK")
            time.sleep(.015)

    original = clipboard(keyboard)

    def check(codes, mods, expected):
        settle(lambda: window.is_active() and view.has_focus())
        need(os.environ.get("AGENT_WORKSPACE_ID") == workspace, "Сменился стенд")
        keyboard.type(codes, mods)
        settle(lambda: b.get_text(*b.get_bounds(), True) == expected)
        need(not b.get_has_selection() and b.get_iter_at_mark(b.get_insert()).get_offset() == len(expected),
             "Курсор GTK после ввода")
        need(not any(b.get_iter_at_offset(i).get_tags() for i in range(len(expected))), "Появились теги")
        need(clipboard(keyboard) == original, "Изменились владелец или содержимое буфера")
        print("GTK 3 —", repr(expected), "без тегов, буфер не изменён", flush=True)

    try:
        b.set_text("заменить")
        b.select_range(*b.get_bounds())
        check([33], [37], "рук")  # Ctrl+P
        check([65, *APPS["GHBDTN"], 65], [], "рук привет ")
        check([30], [37], "рук ghbdtn ")  # Ctrl+U
    finally:
        keyboard.x.XCloseDisplay(keyboard.display)
        window.destroy()


def run(binary, workspace):
    runtime = X["ensure_desktop"](workspace)
    os.environ.update(GDK_BACKEND="x11", XDG_SESSION_TYPE="x11", GSETTINGS_BACKEND="memory",
                      SAL_USE_VCLPLUGIN="gtk3", NO_AT_BRIDGE="1", PULSE_SERVER=f"unix:{runtime}/none",
                      PIPEWIRE_REMOTE="missing", PYTHONDONTWRITEBYTECODE="1")
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)

    def cli(*args):
        return sp.check_output([binary, *args], text=True, timeout=6).strip()

    with X["private_bus"](runtime, "session"), X["private_bus"](runtime, "system"):
        need(cli("status") == "Остановлен", "Профиль занят")
        print(cli("--version"), flush=True)
        for action, letter in (("paste-plain", "p"), ("undo", "u")):
            cli("put", "hotkeys", action, "<Control>" + letter)
        cli("start", "--headless")
        try:
            cmd, path = document()
            with APPS["launched"](cmd, dict(os.environ), Path("writer.log")) as office:
                k = APPS["Keyboard"](office, None, None)
                try:
                    wait(k.focused, "окно Writer")
                    time.sleep(.8)
                    k.prepare(0)
                    k.type([110], [37])  # Ctrl+Home
                    k.type([114] * 2)
                    k.type([114] * 3, [50])
                    k.type([54], [37])  # Ctrl+C
                    time.sleep(.25)
                    before = clipboard(k)
                    print("Writer — скопировано «рук», есть HTML и обычный текст", flush=True)
                    sp.run([binary, "run", "--", "/usr/bin/python3", "-B", Path(__file__).resolve(),
                            binary, "--workspace", workspace, "--fixture"], check=True, timeout=25,
                           start_new_session=True)
                    wait(k.focused, "возврат в Writer")
                    need(before == clipboard(k), "Буфер не сохранился после закрытия GTK")
                    k.type([115], [37])  # Ctrl+End
                    k.type([55], [37])  # Ctrl+V
                    time.sleep(.3)
                    old = path.stat().st_mtime_ns
                    k.type([39], [37])  # Ctrl+S
                    wait(lambda: path.stat().st_mtime_ns != old, "сохранение ODT")
                    verify_document(path)
                finally:
                    k.x.XCloseDisplay(k.display)
        finally:
            cli("stop")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--fixture", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    need(binary.with_name("liblayout_switcher.so").is_file(), "Нет модуля GTK")
    if args.workspace:
        if args.fixture:
            X["ensure_desktop"](args.workspace)
            return fixture(args.workspace)
        return run(binary, args.workspace)
    with tempfile.TemporaryDirectory(prefix="layout-formats-") as root:
        X["isolated"](Path(root).resolve(), binary, False, script=__file__, timeout=65)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError, ValueError, KeyError) as error:
        sys.exit(f"Проверка прервана. {error}")
