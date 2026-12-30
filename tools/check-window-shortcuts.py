"""B07. Open the main window, preferences and diary from a private X11 GtkTextView."""
import argparse
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import time

PANEL = Path(__file__).with_name("check-panel.py").resolve()
panel = runpy.run_path(str(PANEL))
qa = panel["QA"]
need, wait, process = qa["require"], qa["wait_until"], qa["process"]
CASES = (("diary-view", "d", None), ("settings", "j", "settings_row"), ("show", "k", "home"))


def probe(binary, workspace):
    runtime = qa["ensure_desktop"](workspace)
    os.environ.update(GDK_BACKEND="x11", NO_AT_BRIDGE="1", GTK_IM_MODULE="simple",
                      PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing")
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True, timeout=4)

    def cli(*args):
        return sp.check_output([binary, *args], text=True, timeout=4).strip()

    def matches(xid, pid, title):
        need(os.environ["AGENT_WORKSPACE_ID"] == workspace and
             (runtime / "control.sock").is_socket(), "Потерян рабочий стол")
        if not xid.isdigit():
            return False
        props = sp.run(["xprop", "-id", xid, "_NET_WM_PID", "_NET_WM_NAME"],
                       text=True, capture_output=True, timeout=2).stdout
        return f" = {pid}\n" in props and f'"{title}"' in props

    def active(pid, title):
        xid = sp.run(["xdotool", "getactivewindow"], text=True, capture_output=True, timeout=2).stdout.strip()
        return matches(xid, pid, title)

    def visible(pid, title):
        ids = sp.run(["xdotool", "search", "--onlyvisible", "--name", "^" + title + "$"],
                     capture_output=True, text=True, timeout=2).stdout.split()
        return [xid for xid in ids if matches(xid, pid, title)]

    with qa["private_bus"](runtime, "session"), qa["private_bus"](runtime, "system"):
        need(cli("status") == "Остановлен", "Профиль занят")
        for action, letter, _ in CASES:
            cli("put", "hotkeys", action, "<Control>" + letter)
        version = cli("--version")
        env = dict(os.environ, GTK_MODULES=str(panel["observer"](version)))
        command = [binary, "run", "--", "/usr/bin/python3", "-B", PANEL,
                   binary, "--workspace", workspace, "--fixture"]
        with process([binary, "--serve"], env=env, stdout=sp.PIPE) as app:
            os.set_blocking(app.stdout.fileno(), False)
            wait(lambda: f"PID {app.pid}" in cli("status"), "Запуск службы")
            print(version, "· X11 · GtkTextView")
            with process(command, stdin=sp.PIPE, stdout=sp.PIPE, text=True) as editor:
                def ask(name):
                    editor.stdin.write(name + "\n")
                    editor.stdin.flush()
                    return editor.stdout.readline().strip() == "1"

                def focused():
                    return active(editor.pid, panel["EDIT"]) and ask("focused")

                def mapped(page):
                    return any(line.endswith(b"\n") and any(item.startswith(page + ":")
                               for item in line.decode().split()) for line in app.stdout.readlines())

                wait(focused, "Поле тестового редактора")
                need(ask("writable") and ask("intact"), "Тестовый текст")
                # Repeat the diary after hiding its transient parent. Metacity can
                # map it below the editor, independently of shortcut delivery.
                for action, letter, page in (*CASES, CASES[0]):
                    title = panel["TITLE"] if page else "Layout Switcher · Дневник"
                    wait(lambda: not visible(app.pid, title), "Скрытие окна " + title)
                    app.stdout.readlines()  # Ignore observations from a previous window.
                    need(focused(), "Нет фокуса перед " + action)
                    sp.run(["xdotool", "key", "ctrl+" + letter], check=True, timeout=3)
                    wait(lambda: len(visible(app.pid, title)) == 1, "Открытие " + action)
                    if not page:
                        time.sleep(.5)
                        if not active(app.pid, title):
                            need(focused(), "Неизвестный владелец фокуса")
                            xid, = visible(app.pid, title)
                            print("Дневник открыт без фокуса · отдельная активация окна через X11")
                            sp.run(["xdotool", "windowactivate", "--sync", xid], timeout=3, check=True)
                    wait(lambda: active(app.pid, title), action)
                    if page:
                        wait(lambda: mapped(page), "Страница " + page)
                    need(active(app.pid, title), "Нет фокуса перед закрытием")
                    sp.run(["xdotool", "key", "alt+F4"], check=True, timeout=3)
                    wait(focused, "Возврат в редактор")
                    need(ask("intact") and f"PID {app.pid}" in cli("status"), "Текст или процесс изменён")
                    target = {"settings": "Настройки", "show": "Обзор", "diary-view": "Дневник"}[action]
                    print(f"B07 · Ctrl+{letter.upper()} → {action} · {target} · фокус возвращён, текст и PID сохранены")
            cli("stop")
            need(app.wait(timeout=4) == 0, "Завершение службы")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    if args.workspace:
        probe(binary, args.workspace)
    else:
        with tempfile.TemporaryDirectory(prefix="layout-window-shortcuts-") as tmp:
            qa["isolated"](Path(tmp).resolve(), binary, False, script=__file__)
