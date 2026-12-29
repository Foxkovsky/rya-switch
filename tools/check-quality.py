"""Replay JSONL stimuli on isolated X11 desktops. Never reads a labelled dataset.

python3 -B tests/quality/score.py export dev | python3 -B tools/check-quality.py \
    /absolute/path/to/layout-switcher --jobs 4 --output /outside/project/dev.jsonl
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes as c
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
import time

editor = runpy.run_path(str(Path(__file__).with_name("check-editor.py")))
require = editor["require"]
CLOCK = time.monotonic
INTERVAL = 0.120
SETTLE = 2.0
LAYOUTS = ("EN", "RU")


class Keyboard:
    """XTest only on the workspace verified by ensure_desktop()."""
    def __init__(self):
        self.x = x = c.CDLL("libX11.so.6")
        self.test = c.CDLL("libXtst.so.6")
        self.common = c.CDLL("libxkbcommon.so.0")
        x.XOpenDisplay.restype = c.c_void_p
        self.display = c.c_void_p(x.XOpenDisplay(None))
        require(self.display.value, "Xvfb недоступен")
        self.maps = [self.mapping(group) for group in range(2)]
        code, error, version, minor = c.c_int(), c.c_int(), c.c_int(1), c.c_int()
        self.base = c.c_int()
        require(x.XkbQueryExtension(self.display, c.byref(code), c.byref(self.base),
                                    c.byref(error), c.byref(version), c.byref(minor)),
                "Нет расширения XKB")
        # A separate X11 connection receives only XkbStateNotify for group
        # changes. This also catches a change immediately reversed by the app.
        require(x.XkbSelectEventDetails(self.display, 256, 2, 1 << 4, 1 << 4),
                "Не удалось наблюдать смену раскладки")

    def mapping(self, group):
        keys = {}
        # X11 codes for the four alphanumeric rows, plus Space. Skip keypad.
        for shift in (0, 1):
            for code in (*range(10, 22), *range(24, 36), *range(38, 50), *range(51, 62), 65):
                sym = self.x.XkbKeycodeToKeysym(self.display, code, group, shift)
                if not sym and group:
                    # Space and a few number-row keys have one shared group.
                    sym = self.x.XkbKeycodeToKeysym(self.display, code, 0, shift)
                point = self.common.xkb_keysym_to_utf32(sym)
                if point:
                    keys.setdefault(chr(point), (code, shift))
        return keys

    def group(self):
        state = c.create_string_buffer(64)
        require(self.x.XkbGetState(self.display, 256, state) == 0, "Нет группы XKB")
        require(not state.raw[6] & 3, "Остался нажат Shift или включён Caps Lock")
        return state.raw[0]

    def changed(self):
        event = (c.c_long * 24)()
        changed = False
        while self.x.XPending(self.display):
            self.x.XNextEvent(self.display, event)
            changed |= c.c_int.from_buffer(event).value == self.base.value
        return changed

    def prepare(self, group, text):
        require(self.x.XkbLockGroup(self.display, 256, group), "Не удалось установить группу")
        self.x.XSync(self.display, 0)
        require(self.group() == group, "Исходная раскладка не установлена")
        self.changed()
        # Freeze the complete physical sequence before the first key.
        return [self.maps[group][char] for char in text]

    def press(self, code, shift, xid):
        target, reason = c.c_ulong(), c.c_int()
        self.x.XGetInputFocus(self.display, c.byref(target), c.byref(reason))
        if target.value != xid:
            # GTK can focus a private input child of the top-level window.
            root, parent, children, count = c.c_ulong(), c.c_ulong(), c.c_void_p(), c.c_uint()
            require(self.x.XQueryTree(self.display, target, c.byref(root), c.byref(parent),
                                      c.byref(children), c.byref(count)), "Нет окна с фокусом")
            if children.value:
                self.x.XFree(children)
            require(parent.value == xid, "Фокус покинул тестовый редактор")
        if shift:
            self.event(50, 1)
        start = CLOCK()
        self.event(code, 1)
        self.event(code, 0)
        if shift:
            self.event(50, 0)
        self.x.XSync(self.display, 0)
        return start, CLOCK()

    def event(self, code, pressed):
        require(self.test.XTestFakeKeyEvent(self.display, code, pressed, 0), "Ошибка XTest")


def field(workspace):
    editor["ensure_desktop"](workspace)
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("GdkX11", "3.0")
    from gi.repository import GdkX11, GLib, Gtk

    context = GLib.MainContext.default()

    def pump(until):
        while True:
            while context.pending():
                context.iteration(False)
            delay = until - CLOCK()
            if delay <= 0:
                return
            time.sleep(min(delay, 0.005))

    keyboard = Keyboard()
    window = Gtk.Window(title="Layout Switcher — тестовое поле")
    view = Gtk.TextView()
    window.add(view)
    window.show_all()
    window.present()
    view.grab_focus()
    for _ in range(100):
        pump(CLOCK() + 0.02)
        if window.is_active() and view.has_focus():
            break
    require(window.is_active() and view.has_focus(), "Не подтверждено окно GTK 3")
    xid = GdkX11.X11Window.get_xid(window.get_window())
    times = {"intervals": [], "waits": []}

    def exercise(row):
        prefix, typed = row["prefix"], row["typed"]
        initial = LAYOUTS.index(row["layout"])
        sequence = keyboard.prepare(initial, typed)
        buf = Gtk.TextBuffer()
        view.set_buffer(buf)
        buf.set_text(prefix)
        buf.place_cursor(buf.get_end_iter())
        pump(CLOCK() + 0.015)
        require(keyboard.group() == initial, "До набора изменилась раскладка")
        keyboard.changed()
        edits = []
        last_edit = None

        def changed(buffer):
            nonlocal last_edit
            last_edit = CLOCK()
            # Intermediate changes matter, even if the final value is restored.
            edits.append(buffer.get_text(*buffer.get_bounds(), True))

        buf.connect("changed", changed)
        previous = None
        for code, shift in sequence:
            if previous is not None:
                pump(previous + INTERVAL)
            require(view.has_focus() and window.is_active(), "Поле потеряло фокус")
            start, end = keyboard.press(code, shift, xid)
            if previous is not None:
                times["intervals"].append(start - previous)
            previous = start
        pump(end + SETTLE)
        times["waits"].append(CLOCK() - end)
        require(last_edit is not None and last_edit <= end + SETTLE,
                "За две секунды не завершено изменение текста")
        require(view.has_focus() and window.is_active(), "Результат получен в другом окне")
        text = buf.get_text(*buf.get_bounds(), True)
        group = keyboard.group()
        observed = keyboard.changed()
        expected_edits = [prefix + typed[:i + 1] for i in range(len(typed))]
        return {"id": row["id"], "text": text, "layout": LAYOUTS[group],
                "intervened": observed or edits != expected_edits or group != initial}

    try:
        with open("stimuli", encoding="utf-8") as tasks, open("answers", "x", encoding="utf-8") as out:
            for line in tasks:
                result = exercise(json.loads(line))
                out.write(json.dumps(result, ensure_ascii=False) + "\n")
                out.flush()
        Path("times").write_text(json.dumps(times))
    finally:
        window.destroy()
        keyboard.x.XCloseDisplay(keyboard.display)


def desktop(workspace, binary, timeout):
    editor["ensure_desktop"](workspace)
    os.environ.update(GDK_BACKEND="x11", XDG_SESSION_TYPE="x11", NO_AT_BRIDGE="1")
    sp.run(["setxkbmap", "-model", "pc105", "-option", "", "-layout", "us,ru"], check=True)

    def cli(*args):
        return sp.check_output([binary, *args], text=True, timeout=5).strip()

    require(cli("status") == "Остановлен", "Профиль занят")
    for option, value in (("auto", "true"), ("notifications", "false"), ("learning", "false"),
                          ("layout-en", "us"), ("layout-ru", "ru")):
        cli("set", option, value)
        require(cli("get", option) == value, "Не настроено " + option)
    with editor["process"]([binary, "--serve-headless"]) as server:
        editor["wait_until"](lambda: f"PID {server.pid}" in cli("status"), "Запуск Layout Switcher")
        with open("worker.log", "x", encoding="utf-8") as log:
            run = sp.run([binary, "run", "--", sys.executable, "-B", Path(__file__).resolve(), binary,
                          "--field", workspace], timeout=timeout, stderr=log)
        require(run.returncode == 0, Path("worker.log").read_text()[-500:])
        cli("stop")
        require(server.wait(timeout=5) == 0, "Не завершился процесс переключателя")


def replay(binary, jobs, output):
    rows = [json.loads(line) for line in sys.stdin]
    require(rows and len({r["id"] for r in rows}) == len(rows), "Нет заданий или повторены ID")
    for row in rows:
        require(set(row) == {"id", "layout", "prefix", "typed"} and row["typed"].endswith(" ")
                and len(row["typed"].split()) == 1 and row["layout"] in LAYOUTS,
                "Ожидается формат score.py export")
    require(output is not None and not output.exists(), "Нужен новый путь --output")
    require(1 <= jobs <= 8, "Допустимо от 1 до 8 отдельных рабочих столов")

    def fingerprint():
        return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in
                (binary, binary.with_name("liblayout_switcher.so"))}

    before = fingerprint()
    started = CLOCK()
    jobs = min(jobs, len(rows))
    chunks = [[] for _ in range(jobs)]
    loads = [0.0] * jobs
    for row in sorted(rows, key=lambda x: -len(x["typed"])):
        worker = loads.index(min(loads))
        chunks[worker].append(row)
        loads[worker] += SETTLE + INTERVAL * len(row["typed"])

    def run(worker):
        time.sleep(worker * 0.45)
        with tempfile.TemporaryDirectory(prefix="layout-quality-") as tmp:
            root = Path(tmp).resolve()
            data = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in chunks[worker])
            (root / "stimuli").write_text(data, encoding="utf-8")
            timeout = 30 + int(loads[worker] * 1.15)
            editor["isolated"](root, binary, False, script=__file__,
                               extra=["--timeout", str(timeout)], timeout=timeout + 20)
            answers = [json.loads(line) for line in (root / "answers").read_text().splitlines()]
            require([a["id"] for a in answers] == [r["id"] for r in chunks[worker]], "Неполный прогон")
            return answers, json.loads((root / "times").read_text())

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        results = list(pool.map(run, range(jobs)))
    answers = {r["id"]: r for batch, _ in results for r in batch}
    require(fingerprint() == before, "Исполняемые файлы изменились во время проверки")
    report = {"count": len(answers), "jobs": jobs, "elapsed_s": round(CLOCK() - started, 2),
              "binaries_sha256": before}
    for name in ("intervals", "waits"):
        values = [value * 1000 for _, times in results for value in times[name]]
        report[name + "_ms"] = {key: round(value, 3) for key, value in (
            ("min", min(values)), ("mean", sum(values) / len(values)), ("max", max(values)))}
    with output.open("x", encoding="utf-8") as stream:
        os.fchmod(stream.fileno(), 0o600)
        for row in rows:
            stream.write(json.dumps(answers[row["id"]], ensure_ascii=False) + "\n")
    report["observations_sha256"] = hashlib.sha256(output.read_bytes()).hexdigest()
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--jobs", type=int, default=1)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--field", help=argparse.SUPPRESS)
    parser.add_argument("--timeout", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        binary = args.binary.resolve(strict=True)
        if args.field:
            field(args.field)
        elif args.workspace:
            desktop(args.workspace, binary, args.timeout)
        else:
            replay(binary, args.jobs, args.output)
    except (OSError, RuntimeError, sp.SubprocessError, KeyError, ValueError) as error:
        sys.exit(f"Проверка прервана — {error}")
