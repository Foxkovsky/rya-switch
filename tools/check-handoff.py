"""F07 and G01 on a fresh AWL X11 desktop. Requires dex, trayer and Xed.
python3 -B tools/check-handoff.py /absolute/path/layout-switcher [--tools /dir/with/dex-and-trayer]
"""
import argparse
import json
import os
from pathlib import Path
import re
import runpy
import subprocess as sp
import tempfile
import time

TOOLS = Path(__file__).resolve().parent
apps = runpy.run_path(str(TOOLS / "check-apps.py"))
qa = apps["X"]
need, wait, process = qa["require"], qa["wait_until"], qa["process"]


def run(*cmd):
    return sp.check_output(cmd, text=True, timeout=5).strip()


def active(pid):
    xid = sp.run(["xdotool", "getactivewindow"], text=True, capture_output=True).stdout.strip()
    if not xid.isdigit():
        return False
    props = run("xprop", "-id", xid, "_NET_WM_PID", "_NET_WM_NAME")
    return f" = {pid}\n" in props and '"Layout Switcher"' in props


def key(pid, code):
    need(active(pid), "Потерян фокус настроек")
    run("xdotool", "key", "--delay", "18", code)
    time.sleep(.08)


def status_pid(status):
    match = re.search(r"PID (\d+)", status)
    return int(match[1]) if match else None


def autostart(binary, cli, dex, trayer):
    directory = Path(os.environ["XDG_CONFIG_HOME"]) / "autostart"
    directory.mkdir(mode=0o700)
    need(":" not in str(directory), "В пути есть разделитель dex")
    command = [dex, "--autostart", "--search-paths", directory]
    entry = directory / "layout-switcher.desktop"

    def login(enabled):
        need(cli("status") == "Остановлен", "Нужна остановленная служба")
        need(cli("get", "autostart") == str(enabled).lower(), "Флаг автозапуска")
        need(not directory.is_symlink() and list(directory.iterdir()) == ([entry] if enabled else [])
             and not entry.is_symlink(), "Неожиданная запись автозапуска")
        expected = f"Executing command: {binary} --autostart" if enabled else ""
        need(run(*command, "--dry-run") == expected, "Неожиданный план dex")
        run(*command)
        if not enabled:
            time.sleep(.55)
            need(cli("status") == "Остановлен", "Лишний процесс")

    def icon(pid):
        tree = run("xwininfo", "-root", "-tree")
        for xid in re.findall(r"^\s+(0x[0-9a-f]+) ", tree, re.M):
            result = sp.run(["xprop", "-id", xid, "_NET_WM_PID", "_XEMBED_INFO"],
                            text=True, capture_output=True, timeout=2).stdout
            if (f" = {pid}\n" in result and "_XEMBED_INFO(" in result
                    and "IsViewable" in run("xwininfo", "-id", xid)):
                return xid
        return None

    login(False)
    menu = Path(os.environ["XDG_DATA_HOME"]) / "applications"
    menu.mkdir(mode=0o700)
    desktop = runpy.run_path(str(TOOLS.parent / "packaging/install.py"))["desktop"]
    (menu / entry.name).write_text(desktop(TOOLS.parent / "data", binary))
    with process([trayer, "--edge", "top", "--align", "right", "--widthtype", "request",
                  "--height", "32"]) as tray:
        cli("set", "autostart", "true")
        try:
            login(True)
            wait(lambda: "трей есть · окно скрыто" in cli("status"), "Автозапуск со значком")
            pid = status_pid(cli("status"))
            need(pid and Path(f"/proc/{pid}/exe").samefile(binary), "Неверная сборка")
            wait(lambda: icon(pid), "Видимый значок XEmbed")
            for mode in ("menu", "cli", "icon"):
                if mode == "menu":
                    run("gtk-launch", "layout-switcher")
                elif mode == "cli":
                    cli("show")
                else:
                    xid = icon(pid)
                    need(xid and tray.poll() is None, "Нет тестового значка")
                    run("xdotool", "mousemove", "--window", xid, "8", "8", "click", "1")
                wait(lambda: active(pid), "Открытие окна " + mode)
                need(status_pid(cli("status")) == pid, "Смена PID")
                key(pid, "alt+F4")
                wait(lambda: "окно скрыто" in cli("status"), "Скрытие окна")
            tray.terminate()
            tray.wait(timeout=4)
            wait(lambda: "трей недоступен" in cli("status"), "Исчезновение панели")
            cli("show")
            wait(lambda: active(pid), "Открытие без панели")
            key(pid, "alt+F4")
            cli("set", "autostart", "false")
        finally:
            if status_pid(cli("status")):
                cli("stop")
        wait(lambda: cli("status") == "Остановлен", "Завершение перед новым входом")
        login(False)
        print("F07 · dex 0 → 1 → 0, trayer XEmbed, меню, show, значок и снятие панели, один PID", flush=True)


def edit(app):
    os.set_blocking(app.stdout.fileno(), False)

    def focus():
        for _ in range(50):
            lines = app.stdout.readlines()
            if lines:
                row = lines[-1].decode().rstrip("\n").split("\t")
                if len(row) == 4:
                    return row
            time.sleep(.02)
        raise RuntimeError("Нет фокуса GTK")

    def seek(page, value):
        for _ in range(80):
            state = focus()
            if state[0] == page and state[3] == value:
                return
            key(app.pid, "Tab")
        raise RuntimeError("Нет элемента " + value)

    wait(lambda: active(app.pid), "Настройки")
    seek("home", "true")
    need(focus()[1:] == ["GtkSwitch", "Автоматическое исправление", "true"],
         "Автоматика в окне после отказа CLI")
    seek("nav", "Правила и клавиши")
    key(app.pid, "space")
    seek("lists", "exceptions")
    key(app.pid, "Tab")
    key(app.pid, "Down")
    for value in ("xed", "all"):
        key(app.pid, "Tab")
        state = focus()
        need(state[1] == "GtkEntry" and state[3] == value, "Исключение в окне")
    seek("lists", "Удалить")
    key(app.pid, "space")


def handoff(binary, cli):
    source = runpy.run_path(str(TOOLS / "check-controls.py"))["OBSERVER"]
    observer = Path.cwd() / "observe.so"
    sp.run(["cc", "-shared", "-fPIC", "-x", "c", "-", "-o", observer, "-l:libgtk-3.so.0"],
           input=source, text=True, timeout=12, check=True)
    env = dict(os.environ, GTK_MODULES=str(observer))
    command, target = apps["command"]("xed", "x11")
    trace = Path("xed.log")
    with process([binary, "--serve"], env=env, stdout=sp.PIPE) as app:
        wait(lambda: status_pid(cli("status")) == app.pid, "Служба без панели")
        need("трей недоступен" in cli("status"), "Лишняя панель")
        # A temporary override with a visible native action when released.
        cli("put", "hotkeys", "switch", "<Control>a")
        cli("put", "exceptions", "xed", "all")
        need(json.loads(cli("list", "exceptions")) == {"xed": "all"}
             and "xed" not in cli("config"), "Исключение и сводка")
        config = Path(os.environ["XDG_CONFIG_HOME"]) / "layout-switcher/config.json"
        before = config.read_bytes()
        invalid = sp.run([binary, "set", "auto", "maybe"], capture_output=True, timeout=3)
        need(invalid.returncode != 0 and config.read_bytes() == before and cli("get", "auto") == "true"
             and "авто вкл" in cli("status"), "Неверная настройка изменила профиль")
        with apps["launched"]([binary, "run", "--", *command], os.environ, trace) as editor:
            k = apps["Keyboard"](editor, None, trace)
            try:
                def type_word(expected):
                    wait(k.focused, "Фокус тестового Xed")
                    k.prepare(0)
                    k.type(apps["GHBDTN"] + [65])
                    k.type([39], [37])
                    wait(lambda: target.read_text().removesuffix("\n") == expected, "Содержимое Xed")

                def shortcut():
                    k.prepare(0)
                    k.type([38], [37])  # Ctrl+A
                    wait(lambda: k.group() == 1, "Назначение Ctrl+A")

                type_word("ghbdtn ")
                cli("show")
                edit(app)
                wait(lambda: json.loads(cli("list", "exceptions")) == {}, "Удаление через окно")
                key(app.pid, "alt+F4")
                type_word("ghbdtn привет ")
                shortcut()
                cli("stop")
                need(app.wait(timeout=4) == 0, "Остановка")
                type_word("ghbdtn привет ghbdtn ")
                k.type([38], [37])
                selected = sp.check_output(["xclip", "-selection", "primary", "-o"], text=True, timeout=3)
                need(k.group() == 0 and selected.removesuffix("\n") == "ghbdtn привет ghbdtn ",
                     "Возврат Ctrl+A в Xed")
                k.type([115], [37])  # Ctrl+End
                with process([binary, "--serve"]) as restart:
                    wait(lambda: status_pid(cli("status")) == restart.pid, "Перезапуск службы")
                    need(restart.pid != app.pid and json.loads(cli("list", "exceptions")) == {}
                         and cli("get", "auto") == "true", "Сохранность после перезапуска")
                    shortcut()
                    type_word("ghbdtn привет ghbdtn привет ")
                    cli("stop")
                    need(restart.wait(timeout=4) == 0, "Завершение новой службы")
                print("F07 · Ctrl+A меняет язык, после выхода выделяет весь документ, после запуска меняет язык")
                print("G01 · CLI → окно → перезапуск, неверное значение, Xed без замены → с заменой → без → с")
            finally:
                k.x.XCloseDisplay(k.display)


def probe(binary, workspace, tools):
    runtime = qa["ensure_desktop"](workspace)
    os.environ.update(GDK_BACKEND="x11", XDG_SESSION_TYPE="x11", NO_AT_BRIDGE="1",
                      GSETTINGS_BACKEND="memory", GIO_USE_VFS="local", GTK_IM_MODULE="simple",
                      PULSE_SERVER=f"unix:{runtime}/none",
                      PIPEWIRE_REMOTE="missing", PYTHONDONTWRITEBYTECODE="1")
    run("setxkbmap", "-option", "", "-layout", "us,ru")

    def cli(*args):
        return run(binary, *args)

    with qa["private_bus"](runtime, "session"), qa["private_bus"](runtime, "system"):
        need(cli("status") == "Остановлен", "Профиль занят")
        cli("set", "notifications", "false")
        autostart(binary, cli, tools / "dex", tools / "trayer")
        handoff(binary, cli)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--tools", type=Path, default=Path("/usr/bin"))
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    binary, tools = args.binary.resolve(strict=True), args.tools.resolve(strict=True)
    need(binary.name == "layout-switcher" and ":" not in str(binary), "Путь к layout-switcher")
    need(all(os.access(tools / name, os.X_OK) for name in ("dex", "trayer")), "Укажите --tools с dex и trayer")
    if args.workspace:
        probe(binary, args.workspace, tools)
    else:
        with tempfile.TemporaryDirectory(prefix="layout-handoff-") as tmp:
            qa["isolated"](Path(tmp).resolve(), binary, False, script=__file__,
                           extra=["--tools", str(tools)], timeout=80)
