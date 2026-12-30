"""IBus в обычном VS Code без расширений. X11 или вложенный Cinnamon Wayland."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
import time


IBUS = runpy.run_path(str(Path(__file__).with_name("check-system-input.py")))
A = IBUS["apps"]
X, need = A["X"], A["need"]
wait = X["wait_until"]
DEFAULT, ENGINE = IBUS["DEFAULT"], IBUS["ENGINE"]
CTRL, SPACE, BACKSPACE = 37, 65, 22


def verify(k, target, step, expected, layout):
    # Read the saved file, not the editor's transient surrounding-text cache.
    # Ctrl+S is sent only to our focused layout-test.txt on the hidden seat.
    time.sleep(.45)
    k.type([39], [CTRL])
    # The editor writes its buffer asynchronously. A stale copy from the
    # preceding step must not be mistaken for the current text.
    for _ in range(40):
        time.sleep(.06)
        if target.read_text() == expected and k.focused() and "●" not in k.title:
            break
    actual, source = target.read_text(), k.source()
    print(step, repr(actual), source, flush=True)
    need(k.focused() and "●" not in k.title and (actual, source) == (expected, layout),
         "Расхождение на шаге " + step)


def exercise(k, target, cli):
    def clear(group=0):
        k.prepare(group)
        k.type([38], [CTRL])
        k.type([BACKSPACE])

    sample = A["GHBDTN"] + [SPACE]
    nested = bool(k.compositor)
    for group, keys, corrected, lang, next_letter in (
        (0, sample, "привет ", "ru", "s" if nested else "ы"),
        (1, A["HELLO"] + [SPACE], "hello ", "us", "ы" if nested else "s"),
    ):
        clear(group)
        k.type(keys)
        time.sleep(.65)
        # Do not resynchronise XKB between correction and the physical S key.
        # On the nested seat XTest continues to use the outer Xvfb group.
        source = k.source()
        k.type([39])
        verify(k, target, "Исправление и S", corrected + next_letter, lang)
        need(source == lang, "Раскладка до S")
    if nested:
        print("Следующая клавиша использует группу внешнего Xvfb", flush=True)

    clear()
    k.type(A["HELLO"] + [SPACE])
    verify(k, target, "Обычный ввод", "hello ", "us")
    need(cli("pause").startswith("Пауза"), "Пауза")
    k.type(sample)
    verify(k, target, "Пауза", "hello ghbdtn ", "us")
    need(cli("resume").startswith("Работает"), "Возобновление")
    k.type(A["GHBDTN"][:-1] + [53, BACKSPACE, 57, SPACE])
    verify(k, target, "После Backspace", "hello ghbdtn привет ", "ru")
    for keys, expected in (
            ([43, 41, 59, 44, 57, 41, 28, 57], "работает "),
            ([46, 44, 47, 46, 58], "дождь "),
            ([34, 45, 28, 59], "хлеб ")):
        clear()
        k.type(keys + [SPACE])
        verify(k, target, "Клавиши русских букв", expected, "ru")
    clear()
    cli("put", "exceptions", "code", "all")
    k.type(sample)
    verify(k, target, "Исключение", "ghbdtn ", "us")
    cli("remove", "exceptions", "code")
    k.type(sample)
    verify(k, target, "Снятие исключения", "ghbdtn привет ", "ru")
    # Removing a single character from "file.x" does not start a new word.
    # The next letters are still part of the filename.
    clear()
    k.type([41, 31, 46, 26, 60, 53, BACKSPACE] + sample)
    verify(k, target, "Backspace внутри имени файла", "file.ghbdtn ", "us")
    clear()
    k.type(A["GHBDTN"])
    k.type([44], [CTRL, 64])
    verify(k, target, "Ctrl+Alt+J до пробела", "привет", "ru")
    clear()
    k.type(A["GHBDTN"])
    time.sleep(1.2)
    k.type([SPACE])
    verify(k, target, "Пробел после завершения предварительного ввода", "ghbdtn ", "us")


def check(args):
    runtime = X["ensure_desktop"](args.workspace)
    mode = "wayland" if args.cinnamon else "x11"
    os.environ.update(NO_AT_BRIDGE="1", GSETTINGS_BACKEND="memory", GIO_USE_VFS="local",
                      PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing")
    with ExitStack() as stack:
        shell, env = IBUS["session"](stack, runtime, args.cinnamon)
        for key in ("GTK_IM_MODULE", "VSCODE_IPC_HOOK_CLI", "ELECTRON_RUN_AS_NODE"):
            env.pop(key, None)

        def engine():
            return sp.run(["ibus", "engine"], env=env, text=True, capture_output=True,
                          timeout=3).stdout.strip()

        def cli(*command):
            return sp.check_output([args.binary, *command], env=env, text=True, timeout=5).strip()

        choose = ("import gi,sys;gi.require_version('IBus','1.0');from gi.repository import IBus;"
                  "IBus.init();b=IBus.Bus.new();sys.exit(not b.set_global_engine(sys.argv[1]))")
        sp.run([sys.executable, "-BI", "-c", choose, DEFAULT], env=env, check=True, timeout=5)
        wait(lambda: engine() == DEFAULT, "Исходный метод")
        sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
        cmd, target = A["command"]("code", mode)
        cmd[1:1] = ["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"]
        trace = Path("client.log")
        # Keep Electron's Unix socket names short even in a deeply nested project.
        app_env = dict(env, TMPDIR=str(runtime), HTTP_PROXY="http://127.0.0.1:9",
                       HTTPS_PROXY="http://127.0.0.1:9")
        if shell:
            app_env["WAYLAND_DEBUG"] = "client"
        app = stack.enter_context(A["launched"](cmd, app_env, trace))
        k = A["Keyboard"](app, shell, trace)
        stack.callback(k.x.XCloseDisplay, k.display)
        for _ in range(220):
            if k.focused() and target.name in k.title:
                break
            need(app.poll() is None, "VS Code завершился при запуске")
            time.sleep(.1)
        else:
            raise RuntimeError("Не подтверждён фокус VS Code")
        time.sleep(1)
        k.prepare(0)
        k.type([10, SPACE])
        verify(k, target, f"VS Code {mode} без расширения до запуска службы", "1 ", "us")
        need(cli("status") == "Остановлен" and cli("get", "system-input") == "false",
             "Тестовый профиль занят")
        cli("set", "notifications", "false")
        service = stack.enter_context(X["process"]([args.binary, "--serve"], env=env))
        wait(lambda: str(service.pid) in cli("status"), "Запуск службы")
        need(engine() == DEFAULT, "Неявная смена метода")
        cli("set", "system-input", "true")
        wait(lambda: engine() == ENGINE and "IBus подключён" in cli("status"), "Подключение IBus")
        exercise(k, target, cli)
        cli("stop")
        need(service.wait(timeout=4) == 0, "Остановка службы")
        wait(lambda: engine() == DEFAULT, "Возврат метода")
        time.sleep(.3)
        need(engine() == DEFAULT, "Метод изменился при отключении фабрики")
        k.prepare(0)
        k.type([38], [CTRL])
        k.type([BACKSPACE, 11, SPACE] + A["GHBDTN"] + [SPACE])
        verify(k, target, "После выхода", "2 ghbdtn ", "us")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--cinnamon", action="store_true")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.binary = args.binary.resolve(strict=True)
    if args.workspace:
        return check(args)
    with tempfile.TemporaryDirectory(prefix="layout-electron-") as root:
        X["isolated"](Path(root).resolve(), args.binary, args.cinnamon, script=__file__, timeout=80)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError, KeyError, ValueError) as error:
        sys.exit(f"Проверка прервана. {error}")
