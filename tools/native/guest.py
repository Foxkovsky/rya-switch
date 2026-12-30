"""Xed in the disposable guest. Request physical keys only while the test window has focus."""
import json
import os
from pathlib import Path
import re
import subprocess as sp
import runpy
import time

PROGRAM = Path("/home/qa/.local/bin/layout-switcher")
TARGET = Path("/home/qa/layout-test.txt")
TRACE = Path("/tmp/wayland-client")
PAIRS = (("us", "ru", "ghbdtn", "vbh", "ghbdtn ", "привет мир"),
         ("ru", "us", "hello", "world", "руддщ ", "hello world"))


def cli(*args):
    return sp.check_output([PROGRAM, *args], text=True, timeout=5).strip()


def sources():
    return json.loads(sp.check_output([
        "busctl", "--address=" + os.environ["DBUS_SESSION_BUS_ADDRESS"], "--json=short", "call",
        "org.Cinnamon", "/org/Cinnamon", "org.Cinnamon", "GetInputSources"], timeout=3))["data"][0]


def source():
    [current] = [row[1] for row in sources() if row[-1]]
    return current


def wait(condition, message, timeout=5):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() >= deadline:
            raise RuntimeError(f"{message}, source {source()}, text {TARGET.read_text()!r}")
        time.sleep(.025)


def set_source(name):
    [index] = [r[2] for r in sources() if r[:2] == ["xkb", name]]
    sp.run(["busctl", "--address=" + os.environ["DBUS_SESSION_BUS_ADDRESS"], "call",
            "org.Cinnamon", "/org/Cinnamon", "org.Cinnamon", "ActivateInputSourceIndex",
            "i", str(index)], check=True, timeout=3)
    wait(lambda: source() == name, f"source {name}")


def firefox(seq, xed_has_focus):
    # A disposable profile and a file URL. The VM has no network adapter.
    profile = Path.home() / "ff-profile"
    profile.mkdir()
    (profile / "user.js").write_text("""
user_pref("browser.shell.checkDefaultBrowser",false);
user_pref("browser.startup.homepage_override.mstone","ignore");
user_pref("browser.aboutwelcome.enabled",false);
user_pref("datareporting.policy.dataSubmissionEnabled",false);
user_pref("network.captive-portal-service.enabled",false);
user_pref("network.connectivity-service.enabled",false);
user_pref("browser.newtabpage.enabled",false);
""")
    page = Path.home() / "focus.html"
    page.write_text("""<!doctype html><meta charset="utf-8"><title>layout-probe</title>
<input autofocus onfocus="document.title='layout-probe-ready'"
       oninput="document.title='layout-probe-key-'+encodeURIComponent(this.value)">""")
    log = TRACE.with_name("browser-trace")
    with log.open("x") as stream:
        app = sp.Popen(["/usr/lib/firefox/firefox", "--no-remote", "--offline",
                        "--profile", profile, page.as_uri()], stderr=stream,
                       env=dict(os.environ, MOZ_ENABLE_WAYLAND="1", WAYLAND_DEBUG="client"))

        def active(marker):
            if app.poll() is not None:
                raise RuntimeError(f"Firefox exit {app.returncode}, {log.read_text(errors='replace')[-350:]}")
            client = log.read_text(errors="replace")
            titles = re.findall(r'xdg_toplevel[#@]\d+\.set_title\("(.*?)"', client)
            focus = re.findall(r"wl_keyboard[#@]\d+\.(enter|leave)\(", client)
            return (titles and marker in titles[-1] and focus and focus[-1] == "enter"
                    and not xed_has_focus())

        try:
            wait(lambda: active("layout-probe-ready"), "Firefox input focus", 20)
            set_source("us")
            time.sleep(.5)
            if not active("layout-probe-ready") or source() != "us":
                raise RuntimeError("Firefox lost focus or language")
            print("QASTEP", seq, "s", flush=True)
            wait(lambda: active("layout-probe-key-s") and source() == "us", "Firefox key")
            print("QA FIREFOX s us", flush=True)
        finally:
            app.terminate()
            app.wait(timeout=6)


def exercise(app, language):
    seq = 0
    target, trace_path = TARGET, TRACE

    def trace():
        return trace_path.read_text(errors="replace")

    def focused():
        if app.poll() is not None:
            raise RuntimeError(f"Xed exited with {app.returncode}")
        text = trace()
        titles = re.findall(r'xdg_toplevel[#@]\d+\.set_title\("(.*?)"', text)
        focus = re.findall(r"wl_keyboard[#@]\d+\.(enter|leave)\(", text)
        return (Path(f"/proc/{app.pid}/exe").resolve().name == "xed"
                and "liblayout_switcher.so" in Path(f"/proc/{app.pid}/maps").read_text()
                and titles and target.name in titles[-1] and focus and focus[-1] == "enter")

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
        group = {"us": "0", "ru": "1", "de": "2"}[lang]

        def matches():
            groups = re.findall(r"wl_keyboard[#@]\d+\.modifiers\(.*?, (\d+)\)", trace())
            return groups and groups[-1] == group and source() == lang

        wait(matches, f"source {lang}, group {group}")

    def save(expected, lang):
        expect(lang)
        press("save")
        wait(lambda: target.read_text().removesuffix("\n") == expected, "expected " + repr(expected))
        expect(lang)
        print("QA SAVED", repr(target.read_text().removesuffix("\n")), lang, flush=True)
        time.sleep(.3)
        if not language:
            press("all")
            press("clear")

    wait(focused, "Wayland focus")
    time.sleep(.5)
    expect("us")
    if language:
        press("leftshift")
        expect("ru")
        press("s")
        save("ы", "ru")
        original = app
        target = TARGET.with_name("layout-second.txt")
        trace_path = TRACE.with_name("wayland-second")
        target.touch(exist_ok=False)
        with trace_path.open("x") as stream:
            app = sp.Popen([PROGRAM, "run", "--", "xed", "--standalone", target],
                           env=dict(os.environ, WAYLAND_DEBUG="client"), stderr=stream)
            try:
                wait(focused, "second Xed focus")
                time.sleep(.5)
                press("rightshift")
                expect("us")
                press("holdleft")
                expect("us")
                press("s")
                save("s", "us")
            finally:
                app.terminate()
                app.wait(timeout=4)
        app, target, trace_path = original, TARGET, TRACE
        wait(focused, "first Xed focus restored")
        # No intervening key or source request. Check the original document
        # changed, so the first save alone cannot satisfy this assertion.
        expect("ru")
        press("s")
        save("ыы", "ru")
        saved = "ыы"
        if "layoutqa.browser=1" in Path("/proc/cmdline").read_text().split():
            seq += 1
            firefox(seq, focused)
            wait(focused, "Xed focus after Firefox")
            expect("ru")
            press("s")
            saved += "ы"
            save(saved, "ru")
        set_source("de")
        expect("de")
        time.sleep(.25)
        press("rightshift")
        expect("de")
        press("y")
        save(saved + "z", "de")
        cli("stop")
        return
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


class Seat:
    """Check the test surface on the native Wayland seat before each requested edge."""
    compositor = None  # The host XKB group does not supply these events.
    sequence = 0

    def __init__(self, process, shell, trace):
        self.process, self.path, self.title = process, trace, ""

    def focused(self):
        log = self.path.read_text(errors="replace")
        titles = re.findall(r'xdg_toplevel[#@]\d+\.set_title\("(.*?)"\)', log)
        focus = re.findall(r"wl_keyboard[#@]\d+\.(enter|leave)\(", log)
        self.title = titles[-1] if titles else ""
        return "layout-test" in self.title and focus[-1:] == ["enter"]

    def key(self, code, down, delay=.025):
        if not self.focused():
            raise RuntimeError("Lost focus")
        Seat.sequence += 1
        print("QASTEP", Seat.sequence, ("down" if down else "up") + str(code), flush=True)
        time.sleep(delay)

    def type(self, codes, modifiers=(), *, fast=False):
        for mod in modifiers:
            self.key(mod, True)
        for code in codes:
            for down in [True, False]:
                self.key(code, down, .006 if fast else .025)
        for mod in reversed(modifiers):
            self.key(mod, False)

    def source(self):
        return source()

    def prepare(self, group):
        if not self.focused():
            raise RuntimeError("Lost focus before source switch")
        set_source(("us", "ru")[group])
        time.sleep(.25)


def application(name):
    if name not in ("xed", "code", "velocitty", "writer", "firefox"):
        raise ValueError(name)
    os.environ.update(XDG_CONFIG_HOME="/home/qa/.config", XDG_DATA_HOME="/home/qa/.local/share",
                      XDG_CACHE_HOME="/home/qa/.cache", PYTHONDONTWRITEBYTECODE="1", GSK_RENDERER="cairo")
    test = runpy.run_path("/test/check-" + ("apps" if name == "xed" else name) + ".py")
    print("QA", name, cli("--version"), "Cinnamon Wayland")
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    try:
        if name == "xed":
            cli("set", "notifications", "false")
            cli("shortcuts")
            cli("start", "--headless")
            command, target = test["command"]("xed", "wayland")
            trace = runtime / "xed.log"
            with test["launched"]([PROGRAM, "run", "--", *command],
                                  dict(os.environ, WAYLAND_DEBUG="client"), trace) as app:
                test["exercise"]("xed", Seat(app, True, trace), target, cli)
        else:
            test["run_test"](PROGRAM.resolve(strict=True), runtime, True, Seat)
    except Exception:
        for directory in [runtime, Path.cwd()]:
            for trace in directory.glob("*.log"):
                messages = [row for row in trace.read_text(errors="replace").splitlines()
                            if not re.match(r"^\[ *[0-9.]+\]", row)]
                trace_text = trace.read_text(errors="replace")
                print("QA STATE", len(trace_text), (runtime / "ready").exists(),
                      re.findall(r'xdg_toplevel[#@]\d+\.set_title\("(.*?)"\)', trace_text)[-1:],
                      re.findall(r"wl_keyboard[#@]\d+\.(enter|leave)\(", trace_text)[-1:])
                print("QA ERROR", trace.name, "\n".join(messages[-10:])[-720:])
        raise
    print("QA PASS", name, flush=True)


def main():
    if (os.getuid() != 1000 or Path.home() != TARGET.parent or os.environ.get("DISPLAY")
            or os.environ.get("GDK_BACKEND") != "wayland" or "rdinit=/init" not in Path("/proc/cmdline").read_text()):
        raise RuntimeError("Expected disposable guest")
    match = re.search(r"\blayoutqa.app=([a-z0-9]+)\b", Path("/proc/cmdline").read_text())
    if match:
        if "layoutqa.ibus=1" in Path("/proc/cmdline").read_text().split():
            return runpy.run_path("/test/system-input.py")["exercise"](match[1], Seat, cli)
        return application(match[1])
    TARGET.touch(exist_ok=False)
    language = "layoutqa.language=1" in Path("/proc/cmdline").read_text().split()
    if language:
        sp.run(["gsettings", "set", "org.cinnamon.desktop.input-sources", "sources",
                "[('xkb', 'us'), ('xkb', 'ru'), ('xkb', 'de')]"], check=True, timeout=4)
        wait(lambda: [r[1] for r in sources() if r[0] == "xkb"] == ["us", "ru", "de"], "three sources")
        cli("set", "language", "app")
        cli("set", "tap-shift-left", "ru")
        cli("set", "tap-shift-right", "en")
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
            exercise(app, language)
        finally:
            app.terminate()
            app.wait(timeout=4)
    print("QA PASS", flush=True)


if __name__ == "__main__":
    main()
