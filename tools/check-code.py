"""Проверка расширения VS Code в отдельном профиле и на скрытом столе AWL.

python3 -B tools/check-code.py /путь/к/layout-switcher [--cinnamon]
По умолчанию используется X11, с флагом — вложенный Cinnamon Wayland без XWayland.
"""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import sys
import tempfile
import time

TOOLS = Path(__file__).resolve().parent
A = runpy.run_path(str(TOOLS / "check-apps.py"))
X = A["X"]
need = X["require"]
GHBDTN, HELLO = A["GHBDTN"], A["HELLO"]
CTRL, SHIFT, ALT = 37, 50, 64


def exercise(k, target, cli):
    def source(expected):
        try:
            X["wait_until"](lambda: k.focused() and k.source() == expected, "Источник " + expected)
        except RuntimeError:
            if k.focused():
                k.type([39], [CTRL])
                time.sleep(.45)
                print("До таймаута", repr(target.read_text()), k.source(), flush=True)
            raise
        time.sleep(.15)

    def verify(step, expected, layout):
        time.sleep(.24)
        k.type([39], [CTRL])  # Save the real buffer without using the clipboard.
        time.sleep(.45)
        actual = target.read_text()
        active = k.source()
        print(step, repr(actual), active, flush=True)
        need(k.focused() and actual == expected and active == layout, "Расхождение на шаге " + step)

    k.prepare(0)
    k.type([10, 11, 12, 13])
    k.type([113] * 4, [SHIFT])
    k.type([54], [CTRL])
    k.type([22])
    if hasattr(k, "x") and not k.compositor:
        A["interrupt_early"](k)
        k.type([55], [CTRL])
        verify("Прерывание + вставка", "ghbdtn1234", "us")
        k.type([38], [CTRL])
        k.type([22])
    A["early_word"](k, verify)
    k.type([38], [CTRL])
    k.type([22])
    k.prepare(0)
    k.type(GHBDTN)
    source("ru")
    k.type([65])
    k.type([45], [CTRL, ALT, SHIFT])
    source("us")
    verify("Отмена ранней правки с пробелом", "ghbdtn ", "us")
    k.type([38], [CTRL])
    k.type([22])

    # In nested Cinnamon, XTest may still use the group from the outer X server.
    nested = bool(getattr(k, "compositor", None))
    k.type(GHBDTN + [65])
    source("ru")
    k.type([39])
    text = "привет " + ("s" if nested else "ы")
    verify("EN → RU", text, "ru")
    k.prepare(1)
    k.type([65] + HELLO + [65])
    source("us")
    k.type([39])
    text += " hello " + ("ы" if nested else "s")
    verify("RU → EN", text, "us")
    if nested:
        print("Вложенный Cinnamon. После смены источника XTest вводит букву в группе внешнего Xvfb.")

    k.prepare(0)
    k.type([65] + GHBDTN)
    k.type([44], [CTRL, ALT, SHIFT])
    source("ru")
    verify("Слово", text + " привет", "ru")
    k.type([45], [CTRL, ALT, SHIFT])
    source("us")
    verify("Отмена", text + " ghbdtn", "us")
    k.type([113] * 6, [SHIFT])
    k.type([44], [CTRL, ALT, SHIFT])
    source("ru")
    text += " привет"
    verify("Выделение", text, "ru")
    k.type([115])  # End, collapse the selection.

    k.prepare(0)
    k.type([65] + GHBDTN + [22, 57, 65], fast=True)
    source("ru")
    k.type([45], [CTRL, ALT, SHIFT])
    source("us")
    text += " ghbdtn "
    verify("Быстрый ввод и отмена", text, "us")
    k.type(GHBDTN + [65])
    source("ru")
    k.type([55], [CTRL])
    k.type([45], [CTRL, ALT, SHIFT])
    text += "привет 1234"
    verify("Буфер обмена и устаревшая отмена", text, "ru")

    k.prepare(0)
    for step in ("Пауза", "Исключение", "Остановка"):
        if step == "Пауза":
            need("Пауза" in cli("pause"), "Не удалось включить паузу")
        elif step == "Исключение":
            cli("resume")
            cli("put", "exceptions", "code", "all")
        else:
            cli("remove", "exceptions", "code")
            cli("stop")
            X["wait_until"](lambda: cli("status") == "Остановлен", "Остановка")
        k.type([65] + GHBDTN + [65])
        time.sleep(.25)
        k.type([22])
        k.type([44], [CTRL, ALT, SHIFT])
        text += " ghbdtn"
        verify(step, text, "us")


def run_test(binary: Path, runtime: Path, shell, keyboard_factory):
    """Run inside an already isolated desktop with a private session bus."""
    mode = "wayland" if shell else "x11"
    extension = binary.parent / "integrations/code"
    if not extension.is_dir() and binary.parent.name == "debug":
        extension = TOOLS.parent / "src/integrations/code"
    need((extension / "package.json").is_file() and (extension / "extension.js").is_file(),
         "Расширение не найдено")
    with tempfile.TemporaryDirectory(prefix="layout-code-", dir=Path.cwd()) as temp:
        root = Path(temp)
        target = root / (A["MARK"] + ".txt")
        target.touch()
        # A development build can run against the repository adapter. In
        # releases always exercise the actual executable and its sibling files.
        if extension.parent.parent != binary.parent:
            binary = Path(shutil.copy2(binary, root / "layout-switcher"))
            extension = Path(shutil.copytree(extension, root / "integrations/code"))
        data = root / "data"
        ide = data / "layout-switcher/code"
        (ide / "User").mkdir(parents=True)
        (ide / "User/settings.json").write_text(json.dumps({
            "telemetry.telemetryLevel": "off", "update.mode": "none",
            "workbench.startupEditor": "none", "editor.quickSuggestions": False,
            "extensions.autoCheckUpdates": False, "extensions.autoUpdate": False,
            "workbench.tips.enabled": False, "chat.disableAIFeatures": True,
            "files.trimTrailingWhitespace": False, "files.insertFinalNewline": False,
            "git.enabled": False, "extensions.ignoreRecommendations": True}))
        command = [binary, "open", "code", target]
        env = dict(os.environ, GDK_BACKEND=mode, XDG_SESSION_TYPE=mode,
                   XDG_CONFIG_HOME=str(root / "config"), XDG_DATA_HOME=str(data),
                   PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing",
                   HTTP_PROXY="http://127.0.0.1:9", HTTPS_PROXY="http://127.0.0.1:9")
        if shell:
            env.pop("DISPLAY", None)
            env.setdefault("WAYLAND_DISPLAY", "wayland-0")
        for key in ("VSCODE_IPC_HOOK_CLI", "ELECTRON_RUN_AS_NODE", "LAYOUT_SWITCHER_BIN"):
            env.pop(key, None)

        def cli(*args):
            return sp.check_output([binary, *args], env=env, text=True, timeout=6).strip()

        need(cli("status") == "Остановлен", "Профиль занят")
        cli("set", "notifications", "false")
        trace = root / "code.log"
        app_env = dict(env, WAYLAND_DEBUG="client") if shell else env
        print("VS Code", mode, "— open code с отдельным профилем", flush=True)
        try:
            with A["launched"](command, app_env, trace) as app:
                k = keyboard_factory(app, shell, trace)
                try:
                    for _ in range(240):
                        if k.focused() and any(
                            "layout-switcher.layout-switcher" in p.read_text(errors="replace")
                            for p in (ide / "logs").glob("**/exthost.log")
                        ):
                            break
                        need(app.poll() is None, "VS Code завершился при запуске")
                        time.sleep(.1)
                    else:
                        raise RuntimeError("Не подтверждены фокус VS Code и запуск расширения")
                    link = ide.with_name("code-extensions") / "code"
                    need(link.is_symlink() and link.samefile(extension), "Подключено другое расширение")
                    need("Работает" in cli("status"), "Не запустилась служба")
                    time.sleep(.6)
                    exercise(k, target, cli)
                finally:
                    if hasattr(k, "x"):
                        k.x.XCloseDisplay(k.display)
        finally:
            if cli("status") != "Остановлен":
                cli("stop")


def probe(args):
    runtime = X["ensure_desktop"](args.workspace)
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
    os.environ.update(NO_AT_BRIDGE="1", GSETTINGS_BACKEND="memory",
                      PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing")
    with ExitStack() as stack:
        shell = None
        if args.cinnamon:
            shell = stack.enter_context(X["cinnamon_desktop"](runtime))
            # The input-source service is ready before the nested desktop's
            # startup overlay disappears. Do not send keys to that overlay.
            time.sleep(4)
        else:
            for kind in ("session", "system"):
                stack.enter_context(X["private_bus"](runtime, kind))
        run_test(args.binary, runtime, shell, A["Keyboard"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--cinnamon", action="store_true")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.binary = args.binary.resolve(strict=True)
    if args.workspace:
        return probe(args)
    with tempfile.TemporaryDirectory(prefix="layout-check-") as tmp:
        X["isolated"](Path(tmp).resolve(), args.binary, args.cinnamon, script=__file__, timeout=95)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError, ValueError, KeyError) as error:
        sys.exit(f"Проверка прервана. {error}")
