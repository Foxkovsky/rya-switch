"""Проверка установленного приложения в пяти программах на отдельном столе AWL."""
import argparse
from contextlib import contextmanager, ExitStack
import ctypes as C
import json
import os
from pathlib import Path
import re
import runpy
import signal
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import unquote
from xml.etree import ElementTree as ET
import zipfile


TOOLS = Path(__file__).resolve().parent
X = runpy.run_path(str(TOOLS / "check-editor.py"))
need = X["require"]
APPS = ("xed", "firefox", "writer", "code", "velocitty")
MARK = "layout-test"
GHBDTN = [42, 43, 56, 40, 28, 57]
HELLO = [43, 26, 46, 46, 32]


def write_odt(path):
    with zipfile.ZipFile(path, "x") as z:
        z.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        z.writestr("META-INF/manifest.xml", """<manifest:manifest
          xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0">
          <manifest:file-entry manifest:media-type="application/vnd.oasis.opendocument.text" manifest:full-path="/"/>
          <manifest:file-entry manifest:media-type="text/xml" manifest:full-path="content.xml"/>
          </manifest:manifest>""")
        z.writestr("content.xml", """<office:document-content
          xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
          xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
          <office:body><office:text><text:p/></office:text></office:body></office:document-content>""")


def command(app, mode):
    base = Path.cwd()
    target = base / (MARK + ".txt")
    if app == "firefox":
        profile = base / "firefox"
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
        page = base / "local.html"
        page.write_text("""<!doctype html><meta charset="utf-8"><title>layout-test:</title>
<textarea autofocus spellcheck="false" oninput="document.title='layout-test:'+encodeURIComponent(this.value)"></textarea>""")
        return ["firefox", "--no-remote", "--offline", "--profile", profile, page.as_uri()], target
    if app == "writer":
        target = target.with_suffix(".odt")
        write_odt(target)
        return ["libreoffice", "-env:UserInstallation=" + (base / "office").as_uri(),
                "--writer", "--norestore", "--nofirststartwizard", "--nologo", target], target
    if app == "velocitty":
        # No shell: each line is sent only to a private fixture via tee.
        return ["velocitty", "--title", MARK, "--", "/usr/bin/tee", target], target
    target.touch(exist_ok=False)
    if app == "code":
        data = base / "ide"
        (data / "User").mkdir(parents=True)
        (data / "User/settings.json").write_text(json.dumps({
            "telemetry.telemetryLevel": "off", "update.mode": "none",
            "workbench.startupEditor": "none", "editor.quickSuggestions": False,
            "extensions.autoCheckUpdates": False, "extensions.autoUpdate": False,
            "workbench.tips.enabled": False, "chat.disableAIFeatures": True}))
        return ["/usr/share/code/code", "--user-data-dir=" + str(data),
                "--extensions-dir=" + str(base / "extensions"), "--disable-extensions",
                "--disable-gpu", "--ozone-platform=" + mode, "--password-store=basic",
                "--skip-welcome", "--skip-release-notes", target], target
    return ["xed", "--standalone", target], target


class Keyboard:
    def __init__(self, process, compositor, trace):
        self.process, self.compositor, self.trace = process, compositor, trace
        self.x = C.CDLL("libX11.so.6")
        self.test = C.CDLL("libXtst.so.6")
        self.x.XOpenDisplay.restype = C.c_void_p
        self.display = C.c_void_p(self.x.XOpenDisplay(None))
        need(self.display.value, "Нет дисплея Xvfb")
        self.title = ""
        self.log = ""

    def focused(self):
        if self.compositor and self.compositor.poll() is not None:
            raise RuntimeError("Закрылся вложенный рабочий стол")
        wid = sp.run(["xdotool", "getactivewindow"], capture_output=True, text=True).stdout.strip()
        if not wid.isdigit():
            return False
        props = sp.check_output(["xprop", "-id", wid, "_NET_WM_PID", "_NET_WM_NAME"], text=True)
        pid = re.search(r"_NET_WM_PID.*?= (\d+)", props)
        if not pid:
            return False
        if not self.compositor:
            if os.getpgid(int(pid[1])) != self.process.pid:
                return False
            self.title = props
            return MARK in props
        if int(pid[1]) != self.compositor.pid or "cinnamon" not in props.lower():
            return False
        with self.trace.open("rb") as f:
            self.log = f.read().decode(errors="replace")
        titles = re.findall(r'xdg_toplevel[#@]\d+\.set_title\("(.*?)"\)', self.log)
        focus = re.findall(r"wl_keyboard[#@]\d+\.(enter|leave)\(", self.log)
        self.title = titles[-1] if titles else ""
        return MARK in self.title and focus[-1:] == ["enter"]

    def key(self, code, down, delay=.018):
        need(self.focused(), "Изменился фокус окна")
        need(self.test.XTestFakeKeyEvent(self.display, code, down, 0), "Ошибка XTest")
        self.x.XSync(self.display, False)
        if delay:
            time.sleep(delay)

    def type(self, codes, modifiers=(), *, fast=False):
        for mod in modifiers:
            self.key(mod, True)
        for code in codes:
            self.key(code, True, 0 if fast else .018)
            self.key(code, False, 0 if fast else .018)
        for mod in reversed(modifiers):
            self.key(mod, False)

    def group(self):
        state = C.create_string_buffer(64)
        need(self.x.XkbGetState(self.display, 256, state) == 0, "Ошибка XKB")
        return int(state.raw[0])

    def source(self):
        return X["cinnamon_source"]() if self.compositor else ("us", "ru")[self.group()]

    def prepare(self, group, *, parent=True):
        need(self.focused(), "Перед сменой языка потерян фокус")
        if self.compositor:
            sp.run(["busctl", "--address=" + os.environ["DBUS_SESSION_BUS_ADDRESS"], "call",
                    "org.Cinnamon", "/org/Cinnamon", "org.Cinnamon", "ActivateInputSourceIndex",
                    "i", str(group)], check=True, timeout=3)
        if parent:
            need(self.x.XkbLockGroup(self.display, 256, group), "Не удалось задать группу Xvfb")
        self.x.XSync(self.display, False)
        time.sleep(0.3)
        need(self.group() == (group if parent else 0) and self.source() == ("us", "ru")[group],
             "Не удалось подготовить язык")


@contextmanager
def launched(command, env, trace):
    with trace.open("wb") as stream:
        app = sp.Popen(command, env=env, stdin=sp.DEVNULL, stdout=sp.DEVNULL,
                       stderr=stream, start_new_session=True)
        try:
            yield app
        finally:
            # Descendants may outlive launch wrappers such as soffice.
            try:
                os.killpg(app.pid, signal.SIGTERM)
                app.wait(timeout=4)
            except ProcessLookupError:
                app.wait(timeout=1)
            except sp.TimeoutExpired:
                os.killpg(app.pid, signal.SIGKILL)
                app.wait(timeout=3)


def early_word(k, verify):
    """W1, W2 in one buffer. Only the outer Xvfb needs resynchronising."""
    k.prepare(0)
    k.type(GHBDTN)
    X["wait_until"](lambda: k.focused() and k.source() == "ru", "W1 до пробела")
    verify("W1", "привет", "ru")
    if k.compositor:
        # The nested compositor changed group, but the outer XTest seat did not.
        need(k.x.XkbLockGroup(k.display, 256, 1), "Группа Xvfb")
        k.x.XSync(k.display, False)
        need(k.group() == 1 and k.source() == "ru", "Физические клавиши W2")
    k.type([65] + HELLO + [65])
    X["wait_until"](lambda: k.focused() and k.source() == "us", "W2 после пробела")
    verify("W2", "привет hello ", "us")


def interrupt_early(k, arm=None):
    """X11 only. Leave a second real document selected during the pending edit."""
    need(k.focused() and not k.compositor and k.source() == "us", "Исходное окно")
    window = lambda: sp.check_output(["xdotool", "getactivewindow"], text=True).strip()
    def activate(wid, keyboard):
        sp.run(["xdotool", "windowactivate", "--sync", wid], timeout=3, check=True)
        X["wait_until"](keyboard.focused, "Смена фокуса")

    def contents(name):
        return sp.run(["xclip", "-selection", name, "-o"], capture_output=True, timeout=3).stdout

    first = window()
    target = Path.cwd() / "layout-test-interrupt.txt"
    target.write_text("1234 other\n")
    with launched(["xed", "--standalone", target], os.environ, Path("interrupt.log")) as proc:
        other = Keyboard(proc, None, None)
        try:
            X["wait_until"](other.focused, "Тестовое окно Xed")
            second = window()
            time.sleep(.4)
            other.type([110], [37])
            other.type([114] * 4, [50])
            need(contents("primary") == b"1234", "Выделение в Xed")
            clipboard = contents("clipboard")
            activate(first, k)
            if arm:
                arm()
            need(k.source() == "us" and k.focused(), "До прерывания ожидается EN")
            k.type(GHBDTN[:-1])
            started = time.monotonic()
            k.type(GHBDTN[-1:])
            activate(second, other)
            print("A08 X11 — переход в Xed", round(1000 * (time.monotonic() - started)), "мс", k.source(), flush=True)
            time.sleep(.65)
            check = k.source(), k.focused(), contents("primary") == b"1234", contents("clipboard") == clipboard
            need(check == ("us", False, True, True), f"Язык, фокус, выделение и буфер — {check}")
            other.type([114, 39])  # Collapse at the right edge, then mark the caret.
            other.type([39], [37])
            X["wait_until"](lambda: target.read_text() == "1234s other\n", "Текст и курсор Xed")
            activate(first, k)
        finally:
            other.x.XCloseDisplay(other.display)
    X["wait_until"](k.focused, "Возврат после прерывания")


def exercise(app, k, target, cli):
    for _ in range(150):
        if k.focused():
            break
        time.sleep(.1)
    else:
        raise RuntimeError(f"Нет подтверждения фокуса {app}, статус {k.process.poll()}")
    time.sleep(1)
    result = {}

    def snapshot(name):
        time.sleep(.25)
        source = k.source()
        if app == "firefox":
            need(k.focused(), "Потерян фокус браузера")
            m = re.search(r"layout-test:([a-zA-Z0-9%]*)", k.title)
            need(m, "Не найдена тестовая форма")
            value = unquote(m[1])
        else:
            if app == "velocitty":
                k.type([36])
            else:
                k.type([39], [37])
            time.sleep(.4)
            if app == "writer":
                with zipfile.ZipFile(target) as z:
                    p = ET.fromstring(z.read("content.xml")).find(".//{*}p")
                    need(p is not None, "Ошибка чтения ODT")
                    value = "".join(p.itertext())
            else:
                value = target.read_text().rstrip("\n")
        result[name] = (value, source)
        print(name, repr(value), source, flush=True)

    k.prepare(0)
    if app != "velocitty":
        # A local copy of 1234 must survive subsequent corrections.
        k.type([10, 11, 12, 13])
        k.type([113] * 4, [50])
        k.type([54], [37])
        k.type([22])
    k.type(GHBDTN + [65])
    time.sleep(.35)
    k.type([39])
    snapshot("EN")
    k.prepare(1)
    k.type([65] + HELLO + [65])
    time.sleep(.35)
    k.type([39])
    snapshot("RU")
    k.prepare(0)
    if app != "velocitty":
        k.type([65] + GHBDTN)
        k.type([44], [37, 50, 64])
        snapshot("manual")
        # A save in Xed can make the document briefly read-only and
        # invalidate the undo state. Test an immediate undo on a fresh word.
        k.prepare(0)
        k.type([65] + GHBDTN)
        k.type([44], [37, 50, 64])
        time.sleep(.25)
        k.type([45], [37, 50, 64])
        snapshot("undo")
        k.type([113], [37, 50])
        k.type([44], [37, 50, 64])
        snapshot("selection")
        k.type([115], [37])
    k.prepare(0)
    k.type([65] + GHBDTN + [22, 57, 65], fast=True)
    time.sleep(.45)
    if app != "velocitty":
        k.type([45], [37, 50, 64])
        snapshot("auto-undo")
        k.prepare(0)
        k.type(GHBDTN + [65])
        time.sleep(.3)
        k.type([55], [37])
    snapshot("edit")
    k.prepare(0)
    need("Пауза" in cli("pause"), "Не удалось включить паузу")
    k.type([65] + GHBDTN + [65])
    snapshot("pause")
    need("Работает" in cli("resume"), "Не удалось возобновить")
    cli("put", "exceptions", {"writer": "libreoffice"}.get(app, app), "all")
    k.type(GHBDTN + [65])
    snapshot("excluded")
    cli("remove", "exceptions", {"writer": "libreoffice"}.get(app, app))
    cli("stop")
    need(cli("status") == "Остановлен", "Процесс остался после выхода")
    k.type(GHBDTN + [65])
    snapshot("stop")
    if app != "velocitty":
        k.type([44], [37, 50, 64])
        snapshot("released")
        need(result["released"] == result["stop"], "После выхода изменилась строка или раскладка")
    if k.compositor and app == "xed":
        # No switcher running. Change only the inner compositor to isolate
        # whether XTest delivers keys in the parent's group.
        k.prepare(1, parent=False)
        k.type([39])
        snapshot("control")
        need(result["control"][0] in (result["stop"][0] + "s", result["stop"][0] + "ы"),
             "Пропущена контрольная клавиша")
    verify(app, result)


def verify(app, result):
    """Match complete snapshots, including spaces, repeated words and changes of source."""
    def expect(name, value, source):
        need(result[name] == (value, source), f"Иное поведение {app} {name}, сверьте протокол")

    terminal = app == "velocitty"
    # The control key in nested Cinnamon identifies which group XTest uses.
    nested = result.get("control", ("", ""))[0].endswith("s")
    word, language = ("привет", "ru") if app == "xed" else ("ghbdtn", "us")
    reverse, other = ("hello", "us") if app == "xed" else ("руддщ", "ru")
    s = word.capitalize() if app == "writer" else word
    s += " s" if nested or language == "us" else " ы"
    expect("EN", s, language)
    sep = "\n " if terminal else " "
    s += sep + reverse + (" ы" if nested or other == "ru" else " s")
    expect("RU", s, other)
    if terminal:
        s += sep + word + " "
    else:
        s += " " + word
        expect("manual", s, language)
        expect("undo", s + " ghbdtn", "us")
        s += " " + word
        expect("selection", s, language)
        s += " ghbdtn "
        expect("auto-undo", s, "us")
        s += word + " 1234"
    expect("edit", s, language)
    s += sep + "ghbdtn "
    expect("pause", s, "us")
    for step in ("excluded", "stop"):
        s += ("\n" if terminal else "") + "ghbdtn "
        expect(step, s, "us")


def probe(args):
    runtime = X["ensure_desktop"](args.workspace)
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
    os.environ.update(PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing",
                      NO_AT_BRIDGE="1", GSETTINGS_BACKEND="memory", PYTHONDONTWRITEBYTECODE="1")
    mode = "wayland" if args.cinnamon else "x11"
    with ExitStack() as stack:
        shell = None
        if args.cinnamon:
            shell = stack.enter_context(X["cinnamon_desktop"](runtime))
        else:
            for kind in ("session", "system"):
                stack.enter_context(X["private_bus"](runtime, kind))
        env = dict(os.environ, GDK_BACKEND=mode, XDG_SESSION_TYPE=mode, SAL_USE_VCLPLUGIN="gtk3",
                   MOZ_ENABLE_WAYLAND=str(int(args.cinnamon)), MOZ_CRASHREPORTER_DISABLE="1")
        if shell:
            del env["DISPLAY"]
            env.update(WAYLAND_DISPLAY="wayland-0")

        def setup(action):
            sp.run([sys.executable, "-B", args.archive / "install.py", action],
                   env=env, check=True, timeout=10)

        setup("install")
        binary = Path.home() / ".local/bin/layout-switcher"

        def cli(*cmd):
            return sp.check_output([binary, *cmd], env=env, text=True, timeout=6).strip()

        try:
            if args.integrated and args.app != "xed":
                client = runpy.run_path(str(TOOLS / f"check-{args.app}.py"))
                return client["run_test"](binary.resolve(strict=True), runtime, shell, Keyboard)
            cli("set", "notifications", "false")
            cli("put", "hotkeys", "convert", "<Control><Alt><Shift>j")
            cli("put", "hotkeys", "undo", "<Control><Alt><Shift>k")
            print(args.app, mode, cli("start"), flush=True)
            cmd, target = command(args.app, mode)
            trace = Path("client.log")
            app_env = dict(env, WAYLAND_DEBUG="client") if shell else env
            with launched([binary, "run", "--", *cmd], app_env, trace) as app:
                keyboard = Keyboard(app, shell, trace)
                try:
                    exercise(args.app, keyboard, target, cli)
                finally:
                    keyboard.x.XCloseDisplay(keyboard.display)
        finally:
            setup("purge")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--app", choices=APPS)
    parser.add_argument("--cinnamon", action="store_true", help="Вложенный Cinnamon Wayland без XWayland")
    parser.add_argument("--integrated", action="store_true", help="Проверить отдельные подключения версии 0.4.0")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.workspace:
        return probe(args)
    with tempfile.TemporaryDirectory(prefix="layout-apps-") as tmp:
        root = Path(tmp).resolve()
        bundle = runpy.run_path(str(TOOLS / "check-install.py"))["unpack"](args.archive.resolve(), root)
        for app in [args.app] if args.app else APPS:
            work = root / app
            work.mkdir(mode=0o700)
            extra = ["--app", app] + (["--integrated"] if args.integrated else [])
            X["isolated"](work, bundle, args.cinnamon, script=__file__, extra=extra, timeout=115)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError, ValueError, KeyError) as error:
        sys.exit(f"Проверка прервана. {error}")
