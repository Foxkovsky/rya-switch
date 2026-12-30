"""Проверка временного WebExtension в отдельном профиле Firefox без доступа к сайтам."""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import runpy
import socket
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import unquote

TOOLS = Path(__file__).resolve().parent
apps = runpy.run_path(str(TOOLS / "check-apps.py"))
desk = apps["X"]
need = desk["require"]


def install_temporary(profile, directory):
    # Marionette belongs to the disposable test profile. The extension requires
    # a real user gesture even after temporary installation.
    path = profile / "MarionetteActivePort"
    desk["wait_until"](lambda: path.exists() and path.read_text().strip().isdigit(), "Marionette")
    with socket.create_connection(("127.0.0.1", int(path.read_text().strip())), timeout=10) as conn:
        with conn.makefile("rb") as incoming:
            def receive():
                header = b""
                while (c := incoming.read(1)) != b":":
                    need(c.isdigit() and len(header) < 8, "Некорректный ответ Marionette")
                    header += c
                return json.loads(incoming.read(int(header)))

            def command(index, name, params):
                data = json.dumps([0, index, name, params]).encode()
                conn.sendall(str(len(data)).encode() + b":" + data)
                kind, seq, error, result = receive()
                need(kind == 1 and seq == index and not error, f"{name} {str(error)[:350]}")
                return result

            need(receive()["applicationType"] == "gecko", "Ожидается Firefox")
            command(1, "WebDriver:NewSession", {"capabilities": {"alwaysMatch": {}}})
            reply = command(2, "Addon:Install", {"path": str(directory), "temporary": True})
            need("layout-switcher@layout-switcher.local" in str(reply), "Расширение не загружено")


def exercise(k, cli):
    desk["wait_until"](k.focused, "окно с тестовой формой Firefox")
    time.sleep(.6)

    def verify(expected, lang):
        time.sleep(.45)
        need(k.focused(), "Фокус Firefox потерян")
        marker = re.search(r"layout-test:([a-zA-Z0-9%]*)", k.title)
        need(marker, "Нет тестовой страницы")
        actual = unquote(marker[1]), k.source()
        print("Firefox", actual, flush=True)
        need(actual == (expected, lang), f"Ожидалось {(expected, lang)!r}, получено {actual!r}")

    def clear(group=0):
        k.prepare(group)
        k.type([38], [37])
        k.type([22])

    def manual(undo=False):
        k.type([45 if undo else 44], [37, 64, 50])
        time.sleep(.3)

    gh = apps["GHBDTN"]
    k.prepare(0)
    k.type(gh + [65])
    verify("ghbdtn ", "us")
    clear()
    k.type([10, 11, 12, 13])
    k.type([38], [37])
    k.type([54], [37])
    k.type([22])
    def arm():
        k.type([29], [64, 50])  # Alt+Shift+Y
        time.sleep(.65)

    if hasattr(k, "x") and not k.compositor:
        apps["interrupt_early"](k, arm)
        k.type([55], [37])
        verify("ghbdtn1234", "us")
        clear()
    arm()
    apps["early_word"](k, lambda step, text, lang: verify(text, lang))
    clear()
    k.type(gh)
    verify("привет", "ru")
    k.type([65])
    manual(True)
    verify("ghbdtn ", "us")
    for group, keys, result, next_char, lang, original in (
            (0, gh, "привет", "ы", "ru", "ghbdtn"),
            (1, apps["HELLO"], "hello", "s", "us", "руддщ")):
        clear(group)
        k.type(keys + [65])
        verify(result + " ", lang)
        k.type([39])
        verify(result + " " + (("s", "ы")[group] if k.compositor else next_char), lang)
        clear(group)
        k.type(keys)
        manual()
        verify(result, lang)
        manual(True)
        verify(original, ("us", "ru")[group])
        clear(group)
        cli("set", "auto", "false")
        k.type(keys + [65] + keys)
        k.type([38], [37])
        manual()
        verify(result + " " + result, lang)
        manual(True)
        verify(original + " " + original, ("us", "ru")[group])
        cli("set", "auto", "true")
        clear(group)
        k.type(keys + [65])
        verify(result + " ", lang)
        manual(True)
        verify(original + " ", ("us", "ru")[group])
    clear()
    k.type(gh + [22, 57, 65], fast=True)
    verify("привет ", "ru")
    k.type([55], [37])
    verify("привет 1234", "ru")
    for change, restore in [(("pause",), ("resume",)),
                            (("put", "exceptions", "firefox", "all"), ("remove", "exceptions", "firefox"))]:
        clear()
        cli(*change)
        k.type(gh + [65])
        verify("ghbdtn ", "us")
        cli(*restore)
    clear()
    k.type([23])
    k.type([29], [64, 50])
    time.sleep(.4)
    k.type(gh + [65])
    verify("7", "us")
    k.type([23], [50])
    k.type(gh + [65])
    verify("ghbdtn ", "us")
    clear()
    k.type([29], [64, 50])
    time.sleep(.5)
    cli("stop")
    k.type(gh)
    manual()
    k.type([65])
    verify("ghbdtn ", "us")


def run_test(binary: Path, runtime: Path, shell, keyboard_factory):
    mode = "wayland" if shell else "x11"
    env = dict(os.environ, GDK_BACKEND=mode, XDG_SESSION_TYPE=mode, MOZ_ENABLE_WAYLAND=str(int(bool(shell))))
    if shell:
        env.pop("DISPLAY", None)
        env.update(WAYLAND_DISPLAY="wayland-0")

    def cli(*args):
        return sp.check_output([binary, *args], env=env, text=True, timeout=6).strip()

    cmd, _ = apps["command"]("firefox", mode)
    profile = Path.cwd() / "firefox"
    with (profile / "user.js").open("a") as fp:
        fp.write('user_pref("marionette.port", 0);\n')
        # Real focus changes must reach the test page during automation.
        fp.write('user_pref("focusmanager.testmode", false);\n')
    with (Path.cwd() / "local.html").open("a") as fp:
        fp.write("""<input type="password" oninput="document.title='layout-test:'+this.value.length">""")
    cmd.insert(1, "--marionette")
    (Path.home() / ".mozilla").mkdir(exist_ok=True)
    trace = runtime / "browser.log"
    need(cli("status") == "Остановлен", "Профиль занят")
    cli("set", "notifications", "false")
    print(cli("start", "--headless"), flush=True)
    try:
        cli("firefox", "prepare")
        if shell:
            env.update(WAYLAND_DEBUG="client")
        with apps["launched"](cmd, env, trace) as app:
            install_temporary(profile, binary.parent / "integrations/firefox")
            k = keyboard_factory(app, shell, trace)
            try:
                exercise(k, cli)
            finally:
                if hasattr(k, "x"):
                    k.x.XCloseDisplay(k.display)
    finally:
        if cli("status") != "Остановлен":
            cli("stop")
        cli("firefox", "remove")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--cinnamon", action="store_true")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    if not args.workspace:
        with tempfile.TemporaryDirectory(prefix="layout-firefox-") as tmp:
            desk["isolated"](Path(tmp).resolve(), binary, args.cinnamon, script=__file__, timeout=90)
        return
    runtime = desk["ensure_desktop"](args.workspace)
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
    os.environ.update(PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing",
                      NO_AT_BRIDGE="1", GSETTINGS_BACKEND="memory", PYTHONDONTWRITEBYTECODE="1")
    with ExitStack() as stack:
        shell = None
        if args.cinnamon:
            shell = stack.enter_context(desk["cinnamon_desktop"](runtime))
        else:
            for kind in ("session", "system"):
                stack.enter_context(desk["private_bus"](runtime, kind))
        run_test(binary, runtime, shell, apps["Keyboard"])


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError, KeyError, ValueError) as error:
        sys.exit(f"Проверка прервана. {error}")
