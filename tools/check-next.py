"""Проверка следующей клавиши, слова и немедленной отмены в Xed (X11).

python3 -B tools/check-next.py "$PWD/target/debug/layout-switcher"
"""
import argparse
import os
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
import time


APPS = runpy.run_path(str(Path(__file__).with_name("check-apps.py")))
X = APPS["X"]
need, wait = X["require"], X["wait_until"]
MODS = [37, 50, 64]  # Ctrl+Shift+Alt


def exercise(k, target, binary):
    wait(k.focused, "окно Xed")
    module = binary.with_name("liblayout_switcher.so")
    need(str(module.resolve()) in Path(f"/proc/{k.process.pid}/maps").read_text(errors="replace"),
         "В Xed не загружен модуль из проверяемой сборки")
    time.sleep(.5)  # Xed loads the empty file after getting focus.
    need(k.source() == "us", "Исходная раскладка не EN")

    def expect(source, step):
        wait(lambda: k.source() == source, f"XKB {step} → {source}")

    def save(step, expected, source):
        need(k.source() == source, f"Иная раскладка перед сохранением {step}")
        k.type([39], [37])  # Ctrl+S
        data = expected.encode()
        wait(lambda: target.read_bytes() in (data, data + b"\n"), f"Xed {step} {expected!r}")
        actual = target.read_text().removesuffix("\n")
        group = k.source()
        print("X11 Xed", step, repr(actual), group, flush=True)
        need((actual, group) == (expected, source), "Изменились текст или раскладка")
        time.sleep(.2)
        k.type([38], [37])  # Ctrl+A
        k.type([22])        # Backspace

    def switch(source):
        k.type([44], MODS)  # J
        expect(source, "switch")

    # Do not set the XKB group in the harness, even to prepare a test.
    for source, char in (("ru", "ы"), ("us", "s")):
        switch(source)
        k.type([39])  # physical S
        save("switch + s", char, source)

    for start, end, codes, following, expected in (
        ("us", "ru", APPS["GHBDTN"], [55, 56, 43], "привет мир"),         # vbh
        ("ru", "us", APPS["HELLO"], [25, 32, 27, 46, 40], "hello world"),  # world
    ):
        need(k.source() == start, "Изменился исходный язык")
        k.type(codes + [65])
        expect(end, "замена")
        k.type(following)
        save(f"{start} → {end}", expected, end)

    for start, end, codes, original in (
        ("us", "ru", APPS["GHBDTN"], "ghbdtn "),
        ("ru", "us", APPS["HELLO"], "руддщ "),
    ):
        if start == "ru":
            switch(start)
        need(k.source() == start, "Изменился исходный язык")
        k.type(codes + [65])
        expect(end, "замена перед отменой")
        # Saving before undo can make Xed temporarily read-only, clearing undo.
        k.type([45], MODS)  # K
        expect(start, "undo")
        save(f"{start} → {end} → undo", original, start)


def probe(binary, workspace):
    runtime = X["ensure_desktop"](workspace)
    os.environ.update(GDK_BACKEND="x11", XDG_SESSION_TYPE="x11", GSETTINGS_BACKEND="memory",
                      NO_AT_BRIDGE="1", PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing")
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True, timeout=5)

    def cli(*args):
        return sp.check_output([binary, *args], text=True, timeout=5).strip()

    with X["private_bus"](runtime, "session"), X["private_bus"](runtime, "system"):
        need(cli("status") == "Остановлен", "Профиль занят")
        print(cli("--version"), flush=True)
        cli("set", "notifications", "false")
        cli("set", "auto", "true")
        for action, letter in (("switch", "j"), ("undo", "k")):
            cli("put", "hotkeys", action, "<Control><Shift><Alt>" + letter)
        command, target = APPS["command"]("xed", "x11")
        cli("start", "--headless")
        try:
            with APPS["launched"]([binary, "run", "--", *command], dict(os.environ),
                                  Path("xed.log")) as editor:
                keyboard = APPS["Keyboard"](editor, None, None)
                try:
                    exercise(keyboard, target, binary)
                finally:
                    keyboard.x.XCloseDisplay(keyboard.display)
        finally:
            cli("stop")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    need(binary.with_name("liblayout_switcher.so").is_file(), "Нет модуля GTK")
    if args.workspace:
        return probe(binary, args.workspace)
    with tempfile.TemporaryDirectory(prefix="layout-next-") as root:
        X["isolated"](Path(root).resolve(), binary, False, script=__file__, timeout=55)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError, ValueError, KeyError) as error:
        sys.exit(f"Проверка прервана. {error}")
