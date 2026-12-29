"""X11 и Bash Readline в отдельном XTerm. Строки проверяются без нажатия Enter.

python3 -B tools/check-terminal.py "$PWD/target/debug/layout-switcher"
"""
import argparse
import ctypes as c
import importlib.util
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile
import time
import uuid

spec = importlib.util.spec_from_file_location("editor", Path(__file__).with_name("check-editor.py"))
qa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qa)

RC = r"""
set +o history
PS1='test> '
source <(layout-switcher shell bash) || exit 1
capture() {
    printf '%s\n' "$READLINE_LINE" >> "$TEST_RESULT"
    READLINE_LINE=
    READLINE_POINT=0
}
bind -x '"\C-g":capture' || exit 1
touch "$TEST_READY"
"""


def exercise(terminal, env, title, cli, display, x):
    test = c.CDLL("libXtst.so.6")
    test.XTestFakeKeyEvent.argtypes = [c.c_void_p, c.c_uint, c.c_int, c.c_ulong]
    x.XkbGetState.argtypes = [c.c_void_p, c.c_uint, c.c_void_p]
    out = Path(env["TEST_RESULT"])

    def group():
        state = c.create_string_buffer(64)
        qa.require(x.XkbGetState(display, 256, state) == 0, "Ошибка XKB")
        return state.raw[0]

    def focused():
        qa.require(terminal.poll() is None, "XTerm завершился")
        wid = sp.run(["xdotool", "getactivewindow"], capture_output=True, text=True).stdout.strip()
        if not wid.isdigit():
            return False
        props = sp.check_output(["xprop", "-id", wid, "_NET_WM_PID", "WM_NAME"], text=True)
        return f" = {terminal.pid}\n" in props and title in props

    def key(code, down):
        qa.require(focused(), "Изменился фокус окна XTerm")
        qa.require(test.XTestFakeKeyEvent(display, code, down, 0), "Ошибка XTest")
        x.XSync(display, False)
        time.sleep(.035)

    def tap(code):
        key(code, True)
        key(code, False)

    results = []

    def check(label, codes, before, after, expected):
        qa.require(group() == before, "Неверная начальная раскладка")
        for code in codes:
            tap(code)
        tap(65)  # Space invokes the binding in this Bash process.
        qa.wait_until(lambda: group() == after, label + " / XKB")
        tap(39)  # Physical S in the resulting keyboard group.
        key(37, True)
        tap(42)  # Ctrl+G records and clears this synthetic line. Never send Enter.
        key(37, False)
        results.append(expected)
        qa.wait_until(lambda: out.exists() and len(out.read_text().splitlines()) >= len(results),
                      label + " / Ctrl+G")
        qa.require(out.read_text().splitlines() == results and group() == after,
                   f"{label} / ожидалось {expected!r}, получено {out.read_text().splitlines()[-1]!r}")
        print(label, repr(expected), flush=True)

    qa.wait_until(lambda: Path(env["TEST_READY"]).is_file() and focused(), "XTerm и Bash")
    ghbdtn = [42, 43, 56, 40, 28, 57]
    hello = [43, 26, 46, 46, 32]
    check("EN → RU", ghbdtn, 0, 1, "привет ы")
    check("RU → EN", hello, 1, 0, "hello s")
    qa.require("Пауза" in cli("pause"), "Не удалось включить паузу")
    check("Пауза", ghbdtn, 0, 0, "ghbdtn s")
    qa.require("Работает" in cli("resume"), "Не удалось возобновить")
    check("Возобновление EN → RU", ghbdtn, 0, 1, "привет ы")
    check("Возобновление RU → EN", hello, 1, 0, "hello s")
    cli("stop")
    qa.wait_until(lambda: cli("status") == "Остановлен", "Остановка")
    check("Остановка", ghbdtn, 0, 0, "ghbdtn s")


def run(binary, runtime, install):
    if install:
        sp.run([sys.executable, "-B", binary.with_name("install.py"), "install"],
               check=True, stdout=sp.DEVNULL, timeout=15)
        installed = (Path.home() / ".local/bin/layout-switcher").resolve()
        qa.require(installed == Path.home() / ".local/lib/layout-switcher/layout-switcher"
                   and installed.read_bytes() == binary.read_bytes(), "Не подтверждена установленная версия")
        binary = installed
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
    env = dict(os.environ, PATH=f"{binary.parent}:/usr/bin:/bin", LC_ALL="C.UTF-8",
               XDG_SESSION_TYPE="x11", GDK_BACKEND="x11", HISTFILE="/dev/null",
               TEST_RESULT=str(runtime / "result"), TEST_READY=str(runtime / "ready"),
               PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing")
    rcfile = runtime / "bashrc"
    rcfile.write_text(RC)
    title = "layout-test-" + uuid.uuid4().hex

    def cli(*args):
        result = sp.run([binary, *args], env=env, text=True, timeout=5, capture_output=True)
        qa.require(result.returncode == 0 and not result.stderr,
                   f"{args[0]} / код {result.returncode} / stderr {result.stderr!r}")
        return result.stdout.strip()

    qa.require(cli("status") == "Остановлен", "Профиль занят")
    x = c.CDLL("libX11.so.6")
    x.XOpenDisplay.restype = c.c_void_p
    display = c.c_void_p(x.XOpenDisplay(None))
    qa.require(display.value, "Нет дисплея Xvfb")
    try:
        status = cli("start", "--headless")
        qa.require("Работает" in status and "без окна и трея" in status and cli("status") == status,
                   "Не подтверждён фоновый режим")
        pid = str(int(status.split("PID ")[-1]))
        proc = Path("/proc") / pid
        qa.require((proc / "exe").resolve() == binary.resolve()
                   and b"--serve-headless" in (proc / "cmdline").read_bytes().split(b"\0"),
                   "Не подтверждён процесс из проверяемой сборки")
        windows = sp.run(["xdotool", "search", "--onlyvisible", "--pid", pid], capture_output=True)
        qa.require(windows.returncode == 1 and not windows.stdout and not windows.stderr,
                   "Нельзя подтвердить отсутствие видимых окон фонового процесса")
        print(status, flush=True)
        command = ["xterm", "-u8", "-T", title, "-e", "/bin/bash", "--noprofile", "--rcfile", rcfile, "-i"]
        with qa.process(command, env=env) as terminal:
            exercise(terminal, env, title, cli, display, x)
    finally:
        x.XCloseDisplay(display)
        if cli("status") != "Остановлен":
            cli("stop")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--install", action="store_true", help="Установить пакет во временный профиль")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    qa.require(args.binary.is_absolute() and args.binary.is_file() and os.access(args.binary, os.X_OK),
               "Нужен абсолютный путь к программе")
    if args.workspace:
        runtime = qa.ensure_desktop(args.workspace)
        with qa.private_bus(runtime, "session"), qa.private_bus(runtime, "system"):
            run(args.binary, runtime, args.install)
    else:
        with tempfile.TemporaryDirectory(prefix="layout-terminal-") as tmp:
            qa.isolated(Path(tmp).resolve(), args.binary, False, script=__file__,
                        extra=["--install"] if args.install else [], timeout=55)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError, KeyError, ValueError) as error:
        sys.exit(f"Проверка прервана — {error}")
