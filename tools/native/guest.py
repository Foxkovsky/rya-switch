"""Xed in the disposable guest. Request physical keys only while the test window has focus."""
import json
import os
from pathlib import Path
import re
import subprocess as sp
import time

PROGRAM = Path("/home/qa/.local/bin/layout-switcher")
TARGET = Path("/home/qa/layout-test.txt")
TRACE = Path("/tmp/wayland-client")
PAIRS = (("us", "ru", "ghbdtn", "vbh", "ghbdtn ", "привет мир"),
         ("ru", "us", "hello", "world", "руддщ ", "hello world"))


def cli(*args):
    return sp.check_output([PROGRAM, *args], text=True, timeout=5).strip()


def source():
    rows = json.loads(sp.check_output([
        "busctl", "--address=" + os.environ["DBUS_SESSION_BUS_ADDRESS"], "--json=short", "call",
        "org.Cinnamon", "/org/Cinnamon", "org.Cinnamon", "GetInputSources"], timeout=3))["data"][0]
    [current] = [row[1] for row in rows if row[-1]]
    return current


def wait(condition, message):
    deadline = time.monotonic() + 5
    while not condition():
        if time.monotonic() >= deadline:
            raise RuntimeError(f"{message}, source {source()}, text {TARGET.read_text()!r}")
        time.sleep(.025)


def exercise(app):
    seq = 0

    def trace():
        return TRACE.read_text(errors="replace")

    def focused():
        if app.poll() is not None:
            raise RuntimeError(f"Xed exited with {app.returncode}")
        text = trace()
        titles = re.findall(r'xdg_toplevel[#@]\d+\.set_title\("(.*?)"', text)
        focus = re.findall(r"wl_keyboard[#@]\d+\.(enter|leave)\(", text)
        return (Path(f"/proc/{app.pid}/exe").resolve().name == "xed"
                and "liblayout_switcher.so" in Path(f"/proc/{app.pid}/maps").read_text()
                and titles and TARGET.name in titles[-1] and focus and focus[-1] == "enter")

    def press(name):
        nonlocal seq

        def events():
            if not focused():
                raise RuntimeError("Lost focus")
            return len(re.findall(r"wl_keyboard[#@]\d+\.key\(", trace()))

        before = events()
        seq += 1
        print("QASTEP", seq, name, flush=True)
        count = dict(save=4, all=4, switch=8, undo=8).get(name, 2)
        wait(lambda: events() >= before + count, "missing key " + name)
        time.sleep(.055)

    def expect(lang):
        group = {"us": "0", "ru": "1"}[lang]

        def matches():
            groups = re.findall(r"wl_keyboard[#@]\d+\.modifiers\(.*?, (\d+)\)", trace())
            return groups and groups[-1] == group and source() == lang

        wait(matches, f"source {lang}, group {group}")

    def save(expected, lang):
        expect(lang)
        press("save")
        wait(lambda: TARGET.read_text().removesuffix("\n") == expected, "expected " + repr(expected))
        expect(lang)
        print("QA SAVED", repr(TARGET.read_text().removesuffix("\n")), lang, flush=True)
        time.sleep(.3)
        press("all")
        press("clear")

    wait(focused, "Wayland focus")
    time.sleep(.5)
    expect("us")
    for lang, char in (("ru", "ы"), ("us", "s")):
        press("switch")
        expect(lang)
        press("s")
        save(char, lang)
    for undo in (False, True):
        for start, end, keys, following, before, after in PAIRS:
            if undo and start == "ru":
                press("switch")
            expect(start)
            for letter in keys:
                press(letter)
            press("space")
            expect(end)
            if undo:
                press("undo")
                save(before, start)
            else:
                for letter in following:
                    press(letter)
                save(after, end)

    # Keep Xed running after stop. The same hotkey must leave the source alone.
    cli("stop")
    press("switch")
    expect("ru")
    press("s")
    save("ы", "ru")


def main():
    if (os.getuid() != 1000 or Path.home() != TARGET.parent or os.environ.get("DISPLAY")
            or os.environ.get("GDK_BACKEND") != "wayland" or "rdinit=/init" not in Path("/proc/cmdline").read_text()):
        raise RuntimeError("Expected disposable guest")
    TARGET.touch(exist_ok=False)
    print("QA", cli("--version"))
    print("QA", cli("doctor").replace("\n", " / "))
    cli("set", "notifications", "false")
    for name, key in [("undo", "k"), ("switch", "j")]:
        cli("put", "hotkeys", name, "<Control><Alt><Shift>" + key)
    cli("start", "--headless")
    with TRACE.open("x") as stream:
        app = sp.Popen([PROGRAM, "run", "--", "xed", "--standalone", TARGET],
                       env=dict(os.environ, WAYLAND_DEBUG="client"), stderr=stream)
        try:
            exercise(app)
        finally:
            app.terminate()
            app.wait(timeout=4)
    print("QA PASS", flush=True)


if __name__ == "__main__":
    main()
