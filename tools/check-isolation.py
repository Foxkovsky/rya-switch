"""Test independent synthetic profiles, a disabled display and X11 client loss."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile

desk = runpy.run_path(str(Path(__file__).with_name("check-editor.py")))
require = desk["require"]


def run(binary, env, *args, data="", success=True):
    cmd = sp.run([binary, *args], env=env, encoding="utf-8", input=data,
                 capture_output=True, timeout=6)
    require((cmd.returncode == 0) == success and (not cmd.stderr) == success, args[0])
    return cmd.stdout


def records(binary, root):
    root.mkdir(mode=0o700)
    profiles = []
    for user in ("a", "b"):
        home = root / user
        home.mkdir(mode=0o700)
        env = dict(PATH="/usr/bin:/bin", LANG="C.UTF-8", HOME=str(home), XDG_CONFIG_HOME=str(home))
        directory = home / "layout-switcher" / "records"
        profiles.append((env, directory))
        for kind in ("history", "diary"):
            require(not json.loads(run(binary, env, kind, "status"))["enabled"], "Согласие при старте")
            run(binary, env, kind, "enable")
            run(binary, env, "set", "history-persist", "true")
            marker = "isolated-profile-" + user + "-" + kind
            run(binary, env, kind, "add", data=marker)
            for args in [("doctor",), ("config",), (kind, "status")]:
                require(marker not in run(binary, env, *args), "Открытый текст в диагностике")
            for path in directory.iterdir():
                require(path.stat().st_mode & 0o777 == 0o600 and marker.encode() not in path.read_bytes(),
                        "Права или шифрование")
            require(directory.stat().st_mode & 0o777 == 0o700, "Права каталога записей")
        require(run(binary, env, "history", "get", "1").strip() == "isolated-profile-" + user + "-history",
                "Неверная запись")
    (a, first), (b, second) = profiles
    for kind in ("history", "diary"):
        # Simulate another local profile getting a copy of the ciphertext only.
        name = kind + ".bin"
        (second / name).write_bytes((first / name).read_bytes())
        require(not run(binary, b, kind, "status", success=False), "Чужой профиль расшифрован")
        run(binary, a, kind, "clear")
        require(not json.loads(run(binary, a, kind, "status"))["entries"], "Запись вернулась")
    print("Два профиля — чужие зашифрованные файлы отклонены, сводки и очистка проверены")


def disconnect(binary, workspace):
    desk["ensure_desktop"](workspace)
    env = dict(os.environ, GDK_BACKEND="x11", XDG_SESSION_TYPE="x11")
    target = Path.cwd() / "empty.txt"
    target.touch(exist_ok=False)
    run(binary, env, "start", "--headless")
    try:
        # Disconnect only our private Xed connection. The desktop, daemon
        # and all other clients stay alive.
        with desk["process"]([binary, "run", "--", "xed", "--standalone", target],
                             env=env, stderr=sp.PIPE) as app:
            def active():
                p = sp.run(["xdotool", "getactivewindow", "getwindowpid"], capture_output=True, text=True)
                return p.returncode == 0 and p.stdout.strip() == str(app.pid)
            desk["wait_until"](active, "Владелец окна Xed")
            xid = sp.check_output(["xdotool", "getactivewindow"], text=True).strip()
            require(sp.check_output(["xdotool", "getwindowpid", xid], text=True).strip() == str(app.pid)
                    and app.poll() is None, "Владелец соединения")
            sp.run(["xkill", "-id", xid], check=True, stdout=sp.DEVNULL, timeout=4)
            app.wait(timeout=6)
            message = app.stderr.read().lower()
            require(app.returncode != 0, "Xed не сообщил разрыв соединения кодом выхода")
            print("Диагностика отключения в stderr Xed —", "есть" if any(
                s in message for s in (b"lost", b"connection", b"x server", b"broken")
            ) else "нет")
        require(target.read_bytes() == b"" and run(binary, env, "status").startswith("Работает"),
                "Посторонняя вставка или потеря сервиса")
    finally:
        run(binary, env, "stop")
    invalid = dict(env, DISPLAY=":invalid")
    require("дисплей недоступен" in run(binary, invalid, "doctor"), "Отказ X11")
    run(binary, invalid, "start", "--headless", success=False)
    broken = dict(env, GDK_BACKEND="wayland", WAYLAND_DISPLAY=str(Path.cwd() / "no-compositor"))
    broken.pop("DISPLAY", None)
    require("дисплей недоступен" in run(binary, broken, "doctor"), "Недоступный дисплей")
    run(binary, broken, "start", "--headless", success=False)
    print("Разрыв X11 — клиент завершился с ошибкой, демон доступен, файл пуст")
    print("Недоступные X11 и Wayland — doctor и отказ запуска подтверждены")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("binary", type=Path)
    cli.add_argument("--workspace", help=argparse.SUPPRESS)
    options = cli.parse_args()
    binary = options.binary.resolve(strict=True)
    if options.workspace:
        disconnect(binary, options.workspace)
    else:
        with tempfile.TemporaryDirectory(prefix="layout-isolation-") as tmp:
            root = Path(tmp).resolve()
            records(binary, root / "profiles")
            desk["isolated"](root, binary, False, script=__file__)
