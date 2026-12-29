"""Reproduce the Xed input probe on a fresh hidden Xvfb and nested Muffin."""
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


def probe(workspace):
    # Refuse to touch XKB unless this is the private desktop created by the caller.
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    require(os.environ.get("AGENT_WORKSPACE_ID") == workspace
            and runtime.name == workspace and runtime.parent.name == "agent-workspace-linux"
            and (runtime / "control.sock").is_socket()
            and re.fullmatch(r"layout-qa-[a-f0-9]{16}", workspace)
            and os.environ.get("XAUTHORITY") == str(runtime / "Xauthority")
            and Path.home() == Path.cwd() / "home"
            and re.fullmatch(r":\d+", os.environ.get("DISPLAY", "")),
            "Не подтверждён изолированный профиль")
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
    x = ctypes.CDLL("libX11.so.6")
    xtest = ctypes.CDLL("libXtst.so.6")
    x.XOpenDisplay.restype = ctypes.c_void_p
    display = ctypes.c_void_p(x.XOpenDisplay(None))
    require(display.value, "Нет дисплея Xvfb")

    def input_test(mode, compositor=None):
        target = Path(mode + ".txt")
        target.touch(exist_ok=False)
        env = dict(os.environ, GDK_BACKEND=mode, XDG_SESSION_TYPE=mode)
        if compositor:
            del env["DISPLAY"]
            env.update(WAYLAND_DISPLAY="wayland-0", WAYLAND_DEBUG="client")
        trace = Path(mode + ".log")
        with trace.open("wb") as stream:
            editor = sp.Popen(["xed", "--standalone", target], env=env, stderr=stream)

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
            return "muffin" in props and target.name in log and focus[-1:] == ["enter"]

        def key(code, down):
            require(focused(), "Изменился фокус окна")
            require(xtest.XTestFakeKeyEvent(display, code, down, 0), "Ошибка XTest")
            x.XSync(display, False)
            time.sleep(0.035)

        try:
            wait_until(focused, mode + " / Xed")
            word = [42, 43, 56, 40, 28, 57]  # G H B D T N on a US keyboard
            for group, keys in [(0, word + [65]), (1, word), (0, [])]:
                require(x.XkbLockGroup(display, 256, group), "Ошибка переключения XKB")
                x.XSync(display, False)
                time.sleep(0.25)
                for code in keys:
                    key(code, True)
                    key(code, False)
            for code, down in [(37, True), (39, True), (39, False), (37, False)]:  # Ctrl+S
                key(code, down)
            expected = "ghbdtn привет".encode()
            wait_until(lambda: target.read_bytes() in (expected, expected + b"\n"), mode + " / RU+EN")
            print(mode, "ghbdtn привет", flush=True)
        finally:
            editor.terminate()
            editor.wait(timeout=4)

    input_test("x11")
    compositor = sp.Popen(["muffin", "--wayland", "--nested", "--no-x11", "--sm-disable"])
    try:
        wait_until(lambda: (runtime / "wayland-0").is_socket(), "Muffin")
        time.sleep(0.4)
        input_test("wayland", compositor)
    finally:
        compositor.terminate()
        compositor.wait(timeout=4)


def isolated(root):
    # This Mint installation bundles Openbox against an older libxml2.
    # Only the test process resolves the window-manager command to Metacity.
    tools = Path.home() / ".local/share/agent-workspace-linux/bin"
    workspace = "layout-qa-" + uuid.uuid4().hex[:16]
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
    actions = [("workspace_start", dict(acknowledge_hidden_workspace=True, open_viewer=False,
                                       purpose="RU/EN keyboard test", session={"backend": "x11"})),
               ("workspace_run_app", dict(cwd=str(root), timeout_ms=40000, kill_on_timeout=True,
                                          command=[sys.executable, "-B", str(Path(__file__).resolve()), workspace])),
               ("workspace_stop", {}), ("workspace_cleanup_stale", {})]
    messages = [dict(id=1, method="initialize", params=dict(protocolVersion="2025-06-18", capabilities={},
                                                            clientInfo=dict(name="layout-probe", version="1"))),
                dict(method="notifications/initialized", params={})]
    for seq, (action, params) in enumerate(actions, 2):
        messages.append(dict(id=seq, method="tools/call",
                             params=dict(name=action, arguments=dict(id=workspace, **params))))
    data = "".join(json.dumps(dict(jsonrpc="2.0", **msg)) + "\n" for msg in messages)
    try:
        result = sp.run([tools / "awl", "mcp", "--headless"], input=data, text=True, env=env,
                        stdout=sp.PIPE, check=True, timeout=100)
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
            require(run["succeeded"], run["stderr"]["content"][-700:])


if __name__ == "__main__":
    try:
        if len(sys.argv) > 1:
            probe(sys.argv[1])
        else:
            with tempfile.TemporaryDirectory(prefix="layout-qa-") as tmp:
                isolated(Path(tmp).resolve())
    except (OSError, RuntimeError, sp.SubprocessError, KeyError, ValueError) as error:
        sys.exit(f"Проверка прервана — {error}")
