"""Stop a disposable X server inside a hidden workspace. Never kill the workspace's own server."""
import argparse
import os
from pathlib import Path
import runpy
import secrets
import select
import subprocess as sp
import tempfile
import time

apps = runpy.run_path(str(Path(__file__).with_name("check-apps.py")))
desktop = apps["X"]
need = desktop["require"]
wait = desktop["wait_until"]
process = desktop["process"]


def check(binary, workspace):
    runtime = desktop["ensure_desktop"](workspace)
    original = os.environ["DISPLAY"]
    authority = Path.cwd() / "loss.auth"
    authority.touch(mode=0o600, exist_ok=False)
    cookie = secrets.token_hex(16)

    def authorize(display):
        # The server loads the cookie before assigning an unused display number.
        sp.run(["xauth", "-f", authority, "source", "-"],
               input=f"add {display} MIT-MAGIC-COOKIE-1 {cookie}\n", text=True, check=True)

    def cli(*args):
        return sp.check_output([binary, *args], timeout=5, text=True).strip()

    authorize(":0")
    with desktop["private_bus"](runtime, "session"), desktop["private_bus"](runtime, "system"), \
            process(["Xvfb", "-displayfd", "1", "-nolisten", "tcp", "-noreset", "-auth", authority,
                     "-screen", "0", "1024x768x24"], stdout=sp.PIPE, text=True) as server:
        need(select.select([server.stdout], [], [], 6)[0], "Нет нового дисплея")
        number = server.stdout.readline().strip()
        need(number.isdigit() and ":" + number != original and server.poll() is None, "Изоляция X11")
        display = ":" + number
        authorize(display)
        os.environ.update(DISPLAY=display, XAUTHORITY=str(authority), GDK_BACKEND="x11",
                          XDG_SESSION_TYPE="x11", NO_AT_BRIDGE="1")
        sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
        need(cli("status") == "Остановлен", "Профиль занят")
        with process(["metacity", "--sm-disable", "--no-composite"]) as wm, \
                process([binary, "--serve-headless"]) as daemon:
            wait(lambda: f"PID {daemon.pid}" in cli("status"), "Проверка своего процесса")
            cmd, target = apps["command"]("xed", "x11")
            with apps["launched"]([binary, "run", "--", *cmd], dict(os.environ), Path("xed.log")) as editor:
                keyboard = apps["Keyboard"](editor, None, None)
                try:
                    wait(keyboard.focused, "Активное окно Xed")
                    time.sleep(.5)
                    need(os.environ.get("AGENT_WORKSPACE_ID") == workspace and server.poll() is None,
                         "Рабочий стол изменился")
                    keyboard.prepare(0)
                    keyboard.type(apps["GHBDTN"] + [65])
                    wait(lambda: keyboard.source() == "ru", "Смена группы на RU")
                    keyboard.type([39], [37])
                    wait(lambda: target.read_text().rstrip("\n") == "привет ", "Сохранённое слово")
                    before = target.read_bytes()
                finally:
                    keyboard.x.XCloseDisplay(keyboard.display)
                need(editor.poll() is None and daemon.poll() is None and wm.poll() is None,
                     "Процесс завершился раньше отключения")
                server.terminate()
                server.wait(timeout=6)
                editor.wait(timeout=6)
                daemon.wait(timeout=6)
                state = cli("doctor")
                need("дисплей недоступен" in state and "Остановлен" in state, "Диагностика дисплея")
                need(target.read_bytes() == before and cli("status") == "Остановлен", "Повтор правки")
                print("X11 — Xed и обработчик завершились, сохранённый текст не изменился")
                print(state)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    options = parser.parse_args()
    binary = options.binary.resolve(strict=True)
    if options.workspace:
        check(binary, options.workspace)
    else:
        with tempfile.TemporaryDirectory(prefix="layout-x11-loss-") as tmp:
            desktop["isolated"](Path(tmp).resolve(), binary, False, script=__file__)
