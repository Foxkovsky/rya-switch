"""Проверка локальной сборки Layout Switcher в Xed на скрытом X11 и вложенном Wayland.

python3 -B tools/check-editor.py "$PWD/target/debug/layout-switcher"

По умолчанию проверяются X11 и замена текста во вложенном Muffin.
С --cinnamon проверяются текст и активный источник во вложенном Cinnamon Wayland.
"""
import argparse
from contextlib import contextmanager
import ctypes
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import tempfile
import time
import uuid


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def wait_until(check, description):
    for _ in range(100):
        if check():
            return
        time.sleep(0.08)
    raise RuntimeError("Таймаут проверки " + description)


@contextmanager
def process(args, **kw):
    child = sp.Popen(args, **kw)
    try:
        yield child
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=3)
            except sp.TimeoutExpired:
                child.kill()
                child.wait(timeout=3)


def bus_call(kind, name, path, method, *args):
    address = os.environ[f"DBUS_{kind.upper()}_BUS_ADDRESS"]
    result = sp.run(["busctl", "--address=" + address, "--json=short", "call", name, path,
                     name, method, *args], capture_output=True, text=True, timeout=3)
    return None if result.returncode else json.loads(result.stdout)["data"][0]


def cinnamon_source():
    rows = bus_call("session", "org.Cinnamon", "/org/Cinnamon", "GetInputSources") or []
    active = [row[1] for row in rows if row[0] == "xkb" and row[-1]]
    return active[0] if len(active) == 1 else None


@contextmanager
def private_bus(runtime, kind):
    # No service directories: neither bus can activate host session services.
    sock = runtime / (kind + ".sock")
    config = Path(kind + ".conf")
    config.write_text(f'<busconfig><type>{kind}</type><listen>unix:path={sock}</listen>'
                      '<auth>EXTERNAL</auth><policy context="default"><allow user="*"/>'
                      '<allow own="*"/><allow send_destination="*"/><allow receive_sender="*"/>'
                      '</policy></busconfig>')
    os.environ[f"DBUS_{kind.upper()}_BUS_ADDRESS"] = f"unix:path={sock}"
    with process(["dbus-daemon", "--nofork", "--nopidfile", f"--config-file={config}"]) as bus:
        wait_until(sock.is_socket, "D-Bus " + kind)
        owner = bus_call(kind, "org.freedesktop.DBus", "/org/freedesktop/DBus",
                         "GetConnectionUnixProcessID", "s", "org.freedesktop.DBus")
        require(bus.poll() is None and owner == bus.pid, "Чужая шина D-Bus")
        yield


def ensure_desktop(workspace):
    # Refuse to touch XKB unless this is the private desktop created by the caller.
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    require(os.environ.get("AGENT_WORKSPACE_ID") == workspace
            and runtime.name == workspace and runtime.parent.name == "agent-workspace-linux"
            and (runtime / "control.sock").is_socket()
            and re.fullmatch(r"layout-editor-[a-f0-9]{16}", workspace)
            and os.environ.get("XAUTHORITY") == str(runtime / "Xauthority")
            and Path.home() == Path.cwd() / "home"
            and all(Path(os.environ[k]).resolve().parent == Path.cwd() for k in
                    ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "TMPDIR"))
            and re.fullmatch(r":\d+", os.environ.get("DISPLAY", "")),
            "Не подтверждён изолированный профиль")
    return runtime


@contextmanager
def cinnamon_desktop(runtime):
    os.environ.update(GSETTINGS_BACKEND="keyfile", XDG_CURRENT_DESKTOP="X-Cinnamon",
                      PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing")
    with private_bus(runtime, "session"), private_bus(runtime, "system"):
        for key in ("enabled-applets", "enabled-extensions", "enabled-desklets"):
            sp.run(["gsettings", "set", "org.cinnamon", key, "[]"], check=True)
        sp.run(["gsettings", "set", "org.cinnamon.desktop.input-sources", "sources",
                "[('xkb', 'us'), ('xkb', 'ru')]"], check=True)
        with process(["cinnamon", "--wayland", "--nested", "--no-x11", "--sm-disable"]) as shell:
            wait_until(lambda: (runtime / "wayland-0").is_socket()
                       and cinnamon_source() == "us", "Cinnamon")
            yield shell


def probe(workspace, binary, cinnamon, headless=False):
    runtime = ensure_desktop(workspace)
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
    x = ctypes.CDLL("libX11.so.6")
    xtest = ctypes.CDLL("libXtst.so.6")
    x.XOpenDisplay.restype = ctypes.c_void_p
    x.XkbGetState.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p]
    x.XkbLockGroup.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
    xtest.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
    display = ctypes.c_void_p(x.XOpenDisplay(None))
    require(display.value, "Нет дисплея Xvfb")

    def group():
        # The effective keyboard group is the first byte of XkbStateRec.
        state = ctypes.create_string_buffer(64)
        require(x.XkbGetState(display, 256, state) == 0, "Ошибка чтения группы XKB")
        return state.raw[0]

    def input_test(mode, compositor=None):
        target = Path(mode + ".txt")
        target.touch(exist_ok=False)
        profile = Path.cwd() / ("config-" + mode)
        profile.mkdir(mode=0o700)
        env = dict(os.environ, GDK_BACKEND=mode, XDG_SESSION_TYPE=mode, XDG_CONFIG_HOME=str(profile))
        if compositor:
            del env["DISPLAY"]
            env.update(WAYLAND_DISPLAY="wayland-0")

        def cli(*args):
            return sp.check_output([binary, *args], env=env, text=True, timeout=5).strip()

        require(cli("status") == "Остановлен", "Профиль уже используется")
        cli("set", "notifications", "false")
        cli("set", "auto", "true")
        require(cli("get", "auto") == "true" and cli("get", "notifications") == "false",
                "Ошибка сохранения настроек через CLI")
        with process([binary, "--serve-headless" if headless else "--serve"], env=env) as server:
            wait_until(lambda: f"PID {server.pid}" in cli("status"), "Запуск Layout Switcher")
            trace = Path(mode + ".log")
            editor_env = dict(env, WAYLAND_DEBUG="client") if compositor else env
            command = [binary, "run", "--", "xed", "--standalone", target]
            with trace.open("wb") as stream, process(command, env=editor_env, stderr=stream) as editor:
                exercise(editor, compositor, target, trace, cli, mode)
            cli("stop")
            require(server.wait(timeout=4) == 0, "Ошибка завершения Layout Switcher")

    def exercise(editor, compositor, target, trace, cli, mode):
        def focused():
            if editor.poll() is not None or compositor and compositor.poll() is not None:
                raise RuntimeError("Окно закрылось до конца проверки")
            wid = sp.run(["xdotool", "getactivewindow"], capture_output=True, text=True).stdout.strip()
            if not wid.isdigit():
                return False
            props = sp.check_output(["xprop", "-id", wid, "_NET_WM_PID", "_NET_WM_NAME"], text=True)
            if f" = {(compositor or editor).pid}\n" not in props:
                return False
            if not compositor:
                return target.name in props
            log = trace.read_text(errors="replace")
            focus = re.findall(r"wl_keyboard[#@]\d+\.(enter|leave)\(", log)
            shell = "cinnamon" if cinnamon else "muffin"
            return shell in props and target.name in log and focus[-1:] == ["enter"]

        def key(code, down):
            require(focused(), "Изменился фокус окна")
            require(xtest.XTestFakeKeyEvent(display, code, down, 0), "Ошибка XTest")
            x.XSync(display, False)
            time.sleep(0.035)

        def type_word(codes):
            for code in codes + [65]:  # Append exactly one space.
                key(code, True)
                key(code, False)

        def save(expected):
            for code, down in [(37, True), (39, True), (39, False), (37, False)]:  # Ctrl+S
                key(code, down)
            encoded = expected.encode()
            wait_until(lambda: target.read_bytes() in (encoded, encoded + b"\n"),
                       f"{mode} / {expected!r}")
            print(mode, "Xed", repr(expected), flush=True)

        wait_until(focused, mode + " / Xed")
        module = binary.with_name("liblayout_switcher.so").resolve()
        require(str(module) in Path(f"/proc/{editor.pid}/maps").read_text(errors="replace"),
                "Модуль GTK 3 из проверяемой сборки не загружен в Xed")
        time.sleep(0.5)  # Let Xed finish loading the empty document after its first focus event.
        require(group() == 0, "Ожидалась исходная раскладка EN в Xvfb")
        ghbdtn = [42, 43, 56, 40, 28, 57]
        hello = [43, 26, 46, 46, 32]
        if cinnamon:
            require(cinnamon_source() == "us", "Ожидался источник us")
        type_word(ghbdtn)
        save("привет ")
        if cinnamon:
            wait_until(lambda: cinnamon_source() == "ru", "Cinnamon EN → RU")
            print("Cinnamon EN → RU. Для ввода руддщ устанавливаем RU во внешнем Xvfb.", flush=True)
            # Nested Cinnamon consumes XTest keys with the parent X server's group.
            require(focused() and x.XkbLockGroup(display, 256, 1), "Не удалось подготовить Xvfb")
            x.XSync(display, False)
            time.sleep(0.25)
            for code in hello:
                key(code, True)
                key(code, False)
            save("привет руддщ")
            require(cinnamon_source() == "ru", "Источник изменился до пробела")
            key(65, True)
            key(65, False)
            save("привет hello ")
            wait_until(lambda: cinnamon_source() == "us", "Cinnamon RU → EN")
            print("Cinnamon RU → EN", flush=True)
            return
        if compositor:
            print("В Wayland проверен только текст. Системная раскладка не проверялась.", flush=True)
            return
        wait_until(lambda: group() == 1, "X11 / EN → RU")
        print("X11 EN → RU", flush=True)
        type_word(hello)
        wait_until(lambda: group() == 0, "X11 / RU → EN")
        print("X11 RU → EN", flush=True)
        save("привет hello ")

        cli("put", "exceptions", "xed", "all")
        require(json.loads(cli("list", "exceptions")) == {"xed": "all"}, "Исключение не записано")
        type_word(ghbdtn)
        require(group() == 0, "Изменение раскладки в исключении")
        save("привет hello ghbdtn ")
        cli("remove", "exceptions", "xed")
        require(json.loads(cli("list", "exceptions")) == {}, "Исключение не снято")
        require("Пауза" in cli("pause"), "Пауза недоступна")
        type_word(ghbdtn)
        require(group() == 0, "Изменение раскладки на паузе")
        save("привет hello ghbdtn ghbdtn ")
        require("Работает" in cli("resume"), "Не удалось возобновить")
        type_word(ghbdtn)
        wait_until(lambda: group() == 1, "X11 / возобновление")
        type_word(hello)
        wait_until(lambda: group() == 0, "X11 / повторное переключение")
        save("привет hello ghbdtn ghbdtn привет hello ")

    try:
        if cinnamon:
            with cinnamon_desktop(runtime) as shell:
                input_test("wayland", shell)
            return
        input_test("x11")
        with process(["muffin", "--wayland", "--nested", "--no-x11", "--sm-disable"]) as compositor:
            wait_until(lambda: (runtime / "wayland-0").is_socket(), "Muffin")
            time.sleep(0.4)
            input_test("wayland", compositor)
    finally:
        x.XCloseDisplay(display)


def isolated(root, binary, cinnamon, *, script=None, extra=(), timeout=40):
    # This Mint installation bundles Openbox against an older libxml2.
    # Only the test process resolves the window-manager command to Metacity.
    tools = Path.home() / ".local/share/agent-workspace-linux/bin"
    workspace = "layout-editor-" + uuid.uuid4().hex[:16]
    env = {k: os.environ[k] for k in ("USER", "LOGNAME", "XDG_RUNTIME_DIR",
                                       "AGENT_WORKSPACE_PERMISSIONS") if k in os.environ}
    for var in ("HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "TMPDIR"):
        folder = root / var.lower()
        folder.mkdir(mode=0o700)
        env[var] = str(folder)
    env.update(PATH=f"{root}:{tools}:/usr/bin:/bin", LANG="C.UTF-8",
               GSETTINGS_BACKEND="memory", LIBGL_ALWAYS_SOFTWARE="1")
    wm = root / "openbox"
    wm.write_text('#!/bin/sh\nexport GDK_BACKEND=x11\nexec /usr/bin/metacity --sm-disable --no-composite\n')
    wm.chmod(0o700)

    # A headless MCP server owns the entire lifecycle, including teardown on failure.
    command = [sys.executable, "-B", str(Path(script or __file__).resolve()), str(binary), "--workspace", workspace]
    if cinnamon:
        command.append("--cinnamon")
    command.extend(extra)
    actions = [("workspace_start", dict(acknowledge_hidden_workspace=True, open_viewer=False,
                                       purpose="Layout Switcher Xed smoke test", session={"backend": "x11"})),
               ("workspace_run_app", dict(cwd=str(root), timeout_ms=timeout * 1000, tail_bytes=65536,
                                          kill_on_timeout=True, command=command)),
               ("workspace_stop", {})]
    messages = [dict(id=1, method="initialize", params=dict(protocolVersion="2025-06-18", capabilities={},
                                                            clientInfo=dict(name="layout-probe", version="1"))),
                dict(method="notifications/initialized", params={})]
    for seq, (action, params) in enumerate(actions, 2):
        messages.append(dict(id=seq, method="tools/call",
                             params=dict(name=action, arguments=dict(id=workspace, **params))))
    data = "".join(json.dumps(dict(jsonrpc="2.0", **msg)) + "\n" for msg in messages)
    try:
        result = sp.run([tools / "awl", "mcp", "--headless"], input=data, text=True, env=env,
                        stdout=sp.PIPE, check=True, timeout=timeout + 60)
    finally:
        # A timeout or interrupt can kill the MCP transport before workspace_stop.
        socket = Path(env["XDG_RUNTIME_DIR"]) / "agent-workspace-linux" / workspace / "control.sock"
        if socket.is_socket():
            sp.run([tools / "awl", "workspace", "stop", "--id", workspace],
                   env=env, stdout=sp.PIPE, timeout=15, check=True)
    replies = {item["id"]: item for item in map(json.loads, result.stdout.splitlines()) if "id" in item}
    for i, (action, _) in enumerate(actions, 2):
        reply = replies.get(i, {}).get("result", {})
        payload = reply.get("structuredContent") or json.loads(reply.get("content", [{"text":"{}"}])[0]["text"])
        require(payload and payload.get("ok", True), action + " — " + payload.get("message", "ошибка агента"))
        if action == "workspace_run_app":
            run = payload["run"]
            print(run["stdout"]["content"], end="")
            require(run["succeeded"], run["stderr"]["content"][-3000:])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("binary", type=Path, help="Абсолютный путь к layout-switcher")
    parser.add_argument("--cinnamon", action="store_true", help="Проверить Cinnamon Wayland и обе раскладки")
    parser.add_argument("--headless", action="store_true", help="Без окна и трея переключателя")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        require(args.binary.is_absolute() and args.binary.is_file() and os.access(args.binary, os.X_OK),
                "Нужен абсолютный путь к исполняемому файлу")
        require(args.binary.with_name("liblayout_switcher.so").is_file(), "Нет модуля GTK 3 рядом с программой")
        if args.workspace:
            probe(args.workspace, args.binary, args.cinnamon, args.headless)
        else:
            with tempfile.TemporaryDirectory(prefix="layout-editor-") as tmp:
                isolated(Path(tmp).resolve(), args.binary, args.cinnamon,
                         extra=["--headless"] if args.headless else [])
    except (OSError, RuntimeError, sp.SubprocessError, KeyError, ValueError) as error:
        sys.exit(f"Проверка прервана — {error}")
