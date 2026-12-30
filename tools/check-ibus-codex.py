"""Clean ChatGPT/Codex desktop profile, Ctrl+K search only. Never send a message."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import re
import runpy
import subprocess as sp
import sys
import tempfile
import time

test = runpy.run_path(str(Path(__file__).with_name("check-system-input.py")))
desk, apps, need, wait = (test[k] for k in ("desk", "apps", "need", "wait"))


def search_focus(log, in_field):
    focus = re.findall(r"wl_keyboard[#@]\d+\.(enter|leave)\(", log)
    names = re.findall(r'xdg_toplevel[#@]\d+\.set_app_id\("(.*?)"\)', log)
    if focus[-1:] != ["enter"] or names[-1:] != ["chatgpt"]:
        return False
    if not in_field:
        return True
    events = re.findall(r"zwp_text_input_v3[#@]\d+\.(enable|disable)\(", log)
    fields = re.findall(r"zwp_text_input_v3[#@]\d+\.set_content_type\((\d+), (\d+)\)", log)
    return events[-1:] == ["enable"] and fields[-1:] == [("4", "0")]


def command(profile):
    return ["/usr/bin/chatgpt", "--user-data-dir=" + str(profile),
            "--disable-gpu", "--disable-background-networking", "--no-default-browser-check",
            "--no-first-run", "--disable-sync", "--ozone-platform=wayland",
            "--host-resolver-rules=MAP * ~NOTFOUND"]


class SearchKeyboard(apps["Keyboard"]):
    in_field = False

    def focused(self):
        if self.process.poll() is not None or self.compositor.poll() is not None:
            return False
        wid = sp.run(["xdotool", "getactivewindow"], capture_output=True, text=True).stdout.strip()
        if not wid.isdigit():
            return False
        props = sp.check_output(["xprop", "-id", wid, "_NET_WM_PID", "_NET_WM_NAME"], text=True)
        pid = re.search(r"_NET_WM_PID.*?= (\d+)", props)
        if not pid or int(pid[1]) != self.compositor.pid or "cinnamon" not in props.lower():
            return False
        return search_focus(self.trace.read_text(errors="replace"), self.in_field)


def exercise(k, cli, env):
    ctrl = [37]
    sample = test["SAMPLE"]

    def clear(group=0):
        k.prepare(group)
        k.type([38], ctrl)
        k.type([22])

    def check(label, expected, layout):
        time.sleep(1.1)
        need(k.focused(), "Поиск потерял фокус")
        source = k.source()
        # Only the synthetic query in our isolated compositor. Copy once for
        # comparison, never paste. No access to the user's display or clipboard.
        k.type([38], ctrl)
        k.type([54], ctrl)
        time.sleep(.25)
        actual = sp.check_output(["wl-paste", "--no-newline"], env=env, text=True, timeout=3)
        print(label, "текст совпал", actual == expected, source, flush=True)
        need(k.focused() and (actual, source) == (expected, layout), label)

    # XTest follows the outer Xvfb group. The guest has a native keyboard.
    for group, keys, expected, layout in (
            (0, sample, "привет " + ("s" if k.compositor else "ы"), "ru"),
            (1, apps["HELLO"] + [65], "hello " + ("ы" if k.compositor else "s"), "us")):
        clear(group)
        k.type(keys)
        time.sleep(.6)
        need(k.source() == layout, "Источник до следующей S")
        k.type([39])
        check("Пробел и S", expected, layout)
    clear()
    k.type(apps["HELLO"] + [65])
    check("Обычный ввод", "hello ", "us")
    clear()
    cli("pause")
    k.type(sample)
    check("Пауза", "ghbdtn ", "us")
    cli("resume")
    clear()
    k.type(apps["GHBDTN"][:-1] + [53, 22, 57, 65])
    check("После Backspace", "привет ", "ru")
    clear()
    k.type([43, 41, 59, 44, 57, 41, 28, 57, 65])
    check("Клавиша Б внутри слова", "работает ", "ru")
    test["check_prose"](k, clear, check)
    # A manual XKB switch commits the initial in this client. Its Wayland
    # proxy cannot reliably retract committed text. Never duplicate it.
    clear(0)
    k.type([56, 65])
    time.sleep(.25)
    k.prepare(1)
    k.type([27, 41, 27, 65])
    check("Ручная смена после b сохраняет исходный ввод", "b как ", "ru")
    clear()
    cli("put", "exceptions", "codex", "all")
    k.type(sample)
    check("Исключение codex", "ghbdtn ", "us")
    cli("remove", "exceptions", "codex")
    clear()
    k.type(apps["GHBDTN"])
    k.type([44], [37, 64])
    check("Ctrl+Alt+J", "привет", "ru")
    clear()
    k.type(sample)
    time.sleep(.65)
    k.type([30], [37, 64])
    check("Нет отмены после вставки", "привет ", "ru")
    clear()
    k.type(apps["GHBDTN"])
    k.in_field = False
    k.type([9])  # Escape, never Enter.
    time.sleep(1.2)
    need(k.focused() and k.source() == "us", "Смена фокуса")
    k.type([45], ctrl)
    k.in_field = True
    wait(k.focused, "возврат в поиск")
    clear()
    k.type(sample)
    check("После возврата", "привет ", "ru")
    clear()


def check(args):
    runtime = desk["ensure_desktop"](args.workspace)
    os.environ.update(NO_AT_BRIDGE="1", PIPEWIRE_REMOTE="missing",
                      PULSE_SERVER=f"unix:{runtime}/none", XDG_CURRENT_DESKTOP="X-Cinnamon")
    with ExitStack() as stack:
        shell, env = test["session"](stack, runtime, True)
        short = Path(stack.enter_context(tempfile.TemporaryDirectory(
            dir="/tmp/opencode", prefix="layout-search-")))
        client = dict(env, TMPDIR=str(short), CODEX_HOME=str(short / "codex"),
                      WAYLAND_DEBUG="client", HTTP_PROXY="http://127.0.0.1:9",
                      HTTPS_PROXY="http://127.0.0.1:9")
        sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
        code = ("import gi,sys;gi.require_version('IBus','1.0');from gi.repository import IBus;"
                "IBus.init();b=IBus.Bus.new();sys.exit(not b.set_global_engine(sys.argv[1]))")
        sp.run([sys.executable, "-BI", "-c", code, test["DEFAULT"]], env=env, check=True, timeout=5)

        def cli(*command):
            return sp.check_output([args.binary, *command], env=env, text=True, timeout=5).strip()

        def engine():
            return sp.run(["ibus", "engine"], env=env, capture_output=True, text=True,
                          timeout=3).stdout.strip()

        cmd = command(short / "profile")
        log = Path("client.log")
        app = stack.enter_context(apps["launched"](cmd, client, log))
        k = SearchKeyboard(app, shell, log)
        stack.callback(k.x.XCloseDisplay, k.display)
        time.sleep(10)
        wait(k.focused, "окно ChatGPT")
        k.prepare(0)
        k.type([45], [37])
        k.in_field = True
        time.sleep(1)
        wait(k.focused, "обычное поле поиска Ctrl+K")
        need(cli("status") == "Остановлен" and engine() == test["DEFAULT"], "занятый сеанс")
        proc = stack.enter_context(desk["process"]([args.binary, "--serve-headless"], env=env))
        wait(lambda: str(proc.pid) in cli("status"), "служба")
        cli("set", "system-input", "true")
        wait(lambda: engine() == test["ENGINE"] and "IBus подключён" in cli("status"), "IBus")
        try:
            exercise(k, cli, env)
        finally:
            cli("stop")
            proc.wait(timeout=5)
        wait(lambda: engine() == test["DEFAULT"], "возврат исходного метода")
        print("Проверен только поиск Ctrl+K в чистом профиле", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--cinnamon", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.binary = args.binary.resolve(strict=True)
    if args.workspace:
        check(args)
    else:
        with tempfile.TemporaryDirectory(prefix="layout-search-") as root:
            desk["isolated"](Path(root), args.binary, True, script=__file__, timeout=160)
