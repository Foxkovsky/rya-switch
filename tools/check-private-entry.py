"""D08. Synthetic GtkEntry input on a disposable X11 desktop. Requires strace."""
import argparse
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import subprocess as sp
import sys
import tempfile
import time

SCRIPT = Path(__file__).resolve()
desk = runpy.run_path(str(SCRIPT.with_name("check-editor.py")))
need = desk["require"]


def cli(*command):
    return sp.check_output([binary, *command], text=True, timeout=6).strip()


def fixture():
    need(os.environ.get("LAYOUT_SWITCHER_PID") == str(os.getpid()), "Чужой процесс")
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("GdkX11", "3.0")
    from gi.repository import Gtk, GdkX11

    class Unknown(Gtk.Entry):
        pass

    win = Gtk.Window(title="D08-private")
    need(str(binary.with_name("liblayout_switcher.so")) in Path("/proc/self/maps").read_text(),
         "Модуль GTK 3 не загружен")
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    win.add(box)
    entry, other = Gtk.Entry(), Unknown()
    box.add(entry)
    box.add(other)
    win.show_all()
    x, xt = C.CDLL("libX11.so.6"), C.CDLL("libXtst.so.6")
    x.XOpenDisplay.restype = C.c_void_p
    display = C.c_void_p(x.XOpenDisplay(None))
    need(display.value, "Нет дисплея X11")

    def inspect(widget):
        values = [widget.get_tooltip_text(), widget.get_tooltip_markup()]
        if isinstance(widget, Gtk.Label):
            values.append(widget.get_text())
        if isinstance(widget, Gtk.Window):
            values.append(widget.get_title())
        if isinstance(widget, Gtk.Entry):
            values.append(widget.get_placeholder_text())
        need(not any(marker in value for value in values if value for marker in markers),
             "Метка в подсказке или заголовке")
        if isinstance(widget, Gtk.Container):
            for child in widget.get_children():
                inspect(child)

    def settle(delay):
        deadline = time.monotonic() + delay
        while time.monotonic() < deadline:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            for top in Gtk.Window.list_toplevels():
                inspect(top)
            time.sleep(.005)

    def focused():
        # GTK may delegate XGetInputFocus to a private child proxy.
        active = win.get_screen().get_active_window()
        need(win.is_active() and field.has_focus() and isinstance(active, GdkX11.X11Window)
             and active.get_xid() == win.get_window().get_xid(), "Нет фокуса · " + name)

    def group():
        state = C.create_string_buffer(64)
        need(x.XkbGetState(display, 256, state) == 0, "Нет раскладки XKB")
        return state.raw[0]

    def type_text(text):
        for char in text:
            code = x.XKeysymToKeycode(display, ord(char))
            for down in (1, 0):
                focused()
                need(code and xt.XTestFakeKeyEvent(display, code, down, 0), "Ошибка XTest")
                x.XSync(display, False)
                settle(.006)
        settle(.2)
        focused()

    try:
        for index, name in enumerate(CASES):
            field = other if name == "subclass" else entry
            field.set_text("")
            field.set_visibility(name != "hidden")
            field.set_input_purpose(getattr(Gtk.InputPurpose, name)
                                    if name in ("PASSWORD", "PIN", "EMAIL") else Gtk.InputPurpose.FREE_FORM)
            field.set_input_hints(Gtk.InputHints.NO_SPELLCHECK if name == "NO_SPELLCHECK"
                                  else Gtk.InputHints.NONE)
            field.grab_focus()
            settle(.45)
            focused()
            need(x.XkbLockGroup(display, 256, 0), "Не выбрана EN")
            x.XSync(display, False)
            need(group() == 0, "Ожидается EN")
            if name == "pause":
                need("Пауза" in cli("pause"), "Нет паузы")
            if name == "excluded":
                cli("put", "exceptions", "title:D08-private", "all")
            settle(.3)
            prefix = markers[index] + " "
            type_text(prefix + "ghbdtn ")
            allowed = name in ("before", "after")
            expected = prefix + ("привет " if allowed else "ghbdtn ")
            need(field.get_text() == expected and field.get_position() == len(expected)
                 and group() == int(allowed), "Текст, курсор или язык — " + name)
            if name == "before":
                need(x.XkbLockGroup(display, 256, 0), "Нет EN перед проверкой шаблона")
                x.XSync(display, False)
                type_text("zzxy ")
                need(field.get_text() == expected + "expanded ", "Нет контрольной автозамены")
            elif not allowed:
                type_text("zzxy ")
                need(field.get_text() == expected + "zzxy " and group() == 0,
                     "Сработал шаблон — " + name)
                field.select_region(0, -1)
                focused()
                field.emit("copy-clipboard")
                settle(.12)
            if name == "pause":
                cli("resume")
            if name == "excluded":
                cli("remove", "exceptions", "title:D08-private")
            field.set_text("")
        print("GtkEntry · XTest · автоматическая правка EN → RU до и после проверок, шаблон раскрыт")
        print("Без правки, шаблона и смены EN ·", ", ".join(CASES[1:-1]))
        print("Подсказки, подписи и заголовки GTK в тестовом клиенте · меток нет")
    finally:
        win.destroy()
        x.XCloseDisplay(display)


def session():
    need(not (Path(os.environ["XDG_CONFIG_HOME"]) / "layout-switcher").exists()
         and cli("status") == "Остановлен" and cli("get", "single-line") == "false",
         "Нужен новый профиль")
    for key in ("single-line", "learning", "diary", "diary-on-copy", "history", "history-persist"):
        cli("set", key, "true")
    for key in ("diary-words", "learning-count"):
        cli("set", key, "1")
    cli("put", "expansions", "zzxy", "expanded")
    print(cli("--version"), "· профиль X11 · отдельные HOME, XDG и D-Bus", flush=True)
    print("Включены обучение, дневник при копировании и история с сохранением на диск", flush=True)
    with desk["process"]([binary, "--serve"]) as service:
        desk["wait_until"](lambda: f"PID {service.pid}" in cli("status"), "служба")
        try:
            sp.run([binary, "run", "--", sys.executable, "-B", SCRIPT, binary,
                    "--workspace", args.workspace, "--stage", "fixture"], timeout=45, check=True)
            need(service.poll() is None and f"PID {service.pid}" in cli("status"), "Служба завершилась")
            for command in (["status"], ["doctor"], ["config"], ["list", "rules"]):
                result = cli(*command)
                need(not any(marker in result for marker in markers), "Метка в сводке")
            need(json.loads(cli("list", "rules")) == {}, "Сохранено правило")
            for store in ("diary", "history"):
                data = json.loads(cli(store, "status"))
                need(data["enabled"] and data["persist"] and data["entries"] == 0
                     and data["automatic"] == (store == "diary"), "Состояние " + store)
            print("status, doctor, config · меток нет. Дневник, история и правила · 0 записей")
        finally:
            if service.poll() is None:
                cli("stop")
                service.wait(timeout=6)


def probe(runtime):
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
    os.environ.update(GDK_BACKEND="x11", XDG_SESSION_TYPE="x11", NO_AT_BRIDGE="1",
                      GIO_USE_VFS="local", PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing")
    trace = Path("syscalls")
    # Trace the test tree only. Include failed socket attempts and writes to
    # local IPC (including D-Bus notices), without dumping any trace to stdout.
    with desk["private_bus"](runtime, "session"), desk["private_bus"](runtime, "system"):
        run = sp.run(["/usr/bin/strace", "-qq", "-f", "-xx", "-s", "65536",
                      "-e", "trace=%network,write,writev,pwrite64", "-o", trace,
                      sys.executable, "-B", SCRIPT, binary, "--workspace", args.workspace,
                      "--stage", "session"], env=dict(os.environ, D08_SEED=seed),
                     capture_output=True, timeout=65)
    calls = trace.read_bytes()
    def encoded(value):
        return b"".join(b"\\x%02x" % b for b in value)

    # Check that the scanner can actually find both CLI output and the
    # module's own IPC. No test word is needed as a positive control.
    need(b"AF_UNIX" in calls and encoded("RЯ Switch ".encode()) in calls
         and encoded(b"event auto") in calls, "Неполная трассировка")
    need(not re.search(rb"\bAF_INET6?\b", calls), "Обнаружена попытка обращения к IP-сети")
    for marker in markers:
        value = marker.encode()
        need(value not in run.stdout + run.stderr and encoded(value) not in calls,
             "Метка в выводе или IPC")
    need(run.returncode == 0, run.stderr.decode(errors="replace")[:1600])
    for name in ("HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "TMPDIR"):
        for path in Path(os.environ[name]).rglob("*"):
            if path.is_file() and not path.is_symlink():
                data = path.read_bytes()
                need(not any(m.encode() in data for m in markers), "Метка в файле профиля")
    print(run.stdout.decode(), end="")
    print("Профиль, stdout/stderr и трасса записи · меток нет. AF_INET и AF_INET6 · 0 попыток")
    for path in (binary, binary.with_name("liblayout_switcher.so")):
        print(path.name, "SHA-256", hashlib.sha256(path.read_bytes()).hexdigest())


CASES = ("before", "hidden", "PASSWORD", "PIN", "EMAIL", "NO_SPELLCHECK", "subclass",
         "pause", "excluded", "after")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--stage", choices=("session", "fixture"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    if not args.workspace:
        with tempfile.TemporaryDirectory(prefix="layout-private-") as root:
            desk["isolated"](Path(root).resolve(), binary, False, script=SCRIPT, timeout=80)
    else:
        runtime = desk["ensure_desktop"](args.workspace)
        seed = os.environ.get("D08_SEED") if args.stage else secrets.token_hex(8)
        need(seed and re.fullmatch("[0-9a-f]{16}", seed), "Нет тестовых данных")
        markers = [f"7{i}{seed}" for i in range(len(CASES))]
        if args.stage == "fixture":
            fixture()
        elif args.stage == "session":
            session()
        else:
            probe(runtime)
