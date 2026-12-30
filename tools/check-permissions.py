"""Read-only doctor probes in X11 and native Cinnamon Wayland, with private D-Bus policy.

python3 -B tools/check-permissions.py "$PWD/target/debug/layout-switcher" --xwayland
"""
import argparse
import importlib.util
import os
from pathlib import Path
import runpy
import select
import subprocess as sp
import sys
import tempfile
import time

spec = importlib.util.spec_from_file_location("editor", Path(__file__).with_name("check-editor.py"))
desk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desk)
require = desk.require


def doctor(env, *expected):
    result = sp.run([binary, "doctor"], env=env, text=True, capture_output=True, timeout=6)
    require(result.returncode == 0 and not result.stderr, result.stderr or "doctor")
    require(all(line in result.stdout for line in expected), f"Ожидалось {expected}, получено {result.stdout}")
    print(result.stdout.strip(), flush=True)
    return result.stdout


def x11(runtime):
    with desk.private_bus(runtime, "session"), desk.private_bus(runtime, "system"):
        env = dict(os.environ, XDG_SESSION_TYPE="x11", GDK_BACKEND="x11")
        for layout, lang in [("us,ru", "EN"), ("ru,us", "RU"), ("us", "EN")]:
            sp.run(["setxkbmap", "-option", "", "-layout", layout], check=True)
            operation = "Право на смену не проверялось" if "," in layout else "нет пары EN и RU"
            doctor(env, "X11 · XKB", "Активная раскладка — " + lang, operation,
                   "подключённом редакторе GTK 3")
        sp.run(["setxkbmap", "-option", "", "-layout", "de"], check=True)
        doctor(env, "X11 · XKB", "раскладка не распознана", "переключение недоступно")


def xwayland(env, runtime):
    # This optional Xwayland is a client of the private Cinnamon, not the host.
    auth = runtime / "xwayland.auth"
    auth.touch(mode=0o600, exist_ok=False)
    cookie = os.urandom(16).hex()

    def authorize(display):
        sp.run(["xauth", "-q", "-f", auth], input=f"add :{display} . {cookie}\n",
               text=True, check=True, timeout=4)

    authorize(65000)  # Supply the server's cookie before -displayfd allocates a free number.
    command = ["Xwayland", "-displayfd", "1", "-nolisten", "tcp", "-auth", auth,
               "-noreset", "-geometry", "640x480"]
    with desk.process(command, env=env, stdout=sp.PIPE, text=True) as server:
        require(select.select([server.stdout], [], [], 6)[0], "Таймаут Xwayland")
        number = server.stdout.readline().strip()
        require(number.isdigit() and server.poll() is None, "Xwayland не запущен")
        authorize(number)
        xenv = dict(env, GDK_BACKEND="x11", DISPLAY=":" + number, XAUTHORITY=str(auth))
        text = doctor(xenv, "X11 · XKB в сессии Wayland", "только группы X11")
        require("Wayland · Cinnamon" not in text, "Перепутаны XWayland и Wayland")


def editor():
    # An opt-in GTK client of our nested Wayland shell. No access to other windows.
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    require(args.workspace and os.environ.get("AGENT_WORKSPACE_ID") == runtime.name == args.workspace
            and runtime.parent.name == "agent-workspace-linux" and (runtime / "control.sock").is_socket()
            and os.environ.get("DBUS_SESSION_BUS_ADDRESS") == f"unix:path={runtime}/session.sock"
            and os.environ.get("LAYOUT_SWITCHER_PID") == str(os.getpid())
            and "DISPLAY" not in os.environ and os.environ.get("GDK_BACKEND") == "wayland"
            and os.environ.get("WAYLAND_DISPLAY") == "wayland-0", "Сессия редактора")
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gtk
    require(str(binary.with_name("liblayout_switcher.so")) in Path("/proc/self/maps").read_text(),
            "Не подключён модуль GTK")
    window = Gtk.Window(title="Layout Switcher — проверка разрешений")
    view = Gtk.TextView()
    window.add(view)
    window.show_all()
    view.grab_focus()
    buf = view.get_buffer()
    marker = "test-marker-42"
    buf.set_text(marker)

    def settle(delay):
        ready = time.monotonic() + delay
        while time.monotonic() < ready:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            time.sleep(.01)
        require(window.is_active() and view.has_focus(), "Редактор потерял фокус")
        require(buf.get_text(*buf.get_bounds(), True) == marker, "Изменён текст редактора")

    settle(.8)
    while True:
        while not select.select([sys.stdin], [], [], .01)[0]:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
        line = sys.stdin.readline()
        if not line:
            break
        require(line.strip() == "switch", "Неизвестный шаг")
        settle(.05)
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.window = view.get_window(Gtk.TextWindowType.TEXT)
        event.send_event = True
        event.keyval = Gdk.KEY_q
        event.state = Gdk.ModifierType.CONTROL_MASK
        event.set_device(Gdk.Display.get_default().get_default_seat().get_keyboard())
        require(view.event(event), "Модуль не принял сочетание Ctrl+Q")
        settle(.05)
        print("sent", flush=True)
    window.destroy()


def check_switch(env, policy, method, headless):
    warning = "Cinnamon не подтвердил смену раскладки"
    start = ("start", "--headless") if headless else ("start",)

    def cli(*command):
        return sp.check_output([binary, *command], text=True, env=env, timeout=5).strip()

    def press(source, failed):
        client.stdin.write("switch\n")
        client.stdin.flush()
        require(select.select([client.stdout], [], [], 5)[0] and client.stdout.readline().strip() == "sent",
                "Редактор не обработал сочетание")
        lang = "EN" if source == "us" else "RU"

        def confirmed():
            state = cli("status")
            return (warning in state) == failed and f" · {lang} · " in state

        desk.wait_until(confirmed, "ожидаемое состояние смены после Ctrl+Q")
        require(desk.cinnamon_source() == source, "Неожиданный источник после Ctrl+Q")
        for command in ("status", "doctor", "status"):
            text = cli(command)
            require((warning in text) == failed and "test-marker" not in text, command + " — состояние смены")
            require(f" · {lang} · " in text, command + " — язык службы")
        require(desk.cinnamon_source() == source, "Диагностика изменила источник")
        print("GTK Ctrl+Q", "headless" if headless else "GUI", lang,
              "нет подтверждения" if failed else "подтверждено", flush=True)

    require(cli("status") == "Остановлен", "Профиль занят")
    cli("put", "hotkeys", "switch", "<Control>q")
    try:
        cli(*start)
        profile = Path(env["XDG_CONFIG_HOME"]) / "layout-switcher" / "config.json"
        saved = profile.read_bytes()
        policy(method)
        command = [binary, "run", "--", sys.executable, "-B", Path(__file__).resolve(), binary,
                   "--workspace", args.workspace, "--editor"]
        with desk.process(command, env=env, stdin=sp.PIPE, stdout=sp.PIPE, text=True) as client:
            press("us", True)
            cli("stop")
            require(cli("status") == "Остановлен", "Остановка после отказа")
            require(warning not in cli(*start), "Предупреждение пережило перезапуск")
            require(saved == profile.read_bytes(), "Отказ изменил настройки")
            press("us", True)
            policy()
            press("ru", False)
            press("us", False)
            client.stdin.close()
            require(client.wait(timeout=5) == 0, "Завершение редактора")
    finally:
        policy()
        if cli("status") != "Остановлен":
            cli("stop")
        cli("remove", "hotkeys", "switch")


def type_after_denial(env, shell, policy, method):
    """Check a real key and saved file after the private bus refuses the request."""
    helpers = runpy.run_path(str(Path(__file__).with_name("check-apps.py")))
    trace = Path("refused.log")
    command, target = helpers["command"]("xed", "wayland")

    def cli(*cmd):
        return sp.check_output([binary, *cmd], env=env, text=True, timeout=6).strip()

    require(cli("status") == "Остановлен", "Профиль занят")
    cli("put", "hotkeys", "switch", "<Control><Alt><Shift>j")
    try:
        cli("start", "--headless")
        with helpers["launched"]([binary, "run", "--", *command],
                                 dict(env, WAYLAND_DEBUG="client"), trace) as app:
            keyboard = helpers["Keyboard"](app, shell, trace)
            try:
                desk.wait_until(keyboard.focused, "окно Xed")
                keyboard.prepare(0)
                policy(method)
                keyboard.type([44], [37, 50, 64])
                warning = "Cinnamon не подтвердил смену раскладки"
                desk.wait_until(lambda: warning in cli("status"), "предупреждение при отказе")
                keyboard.type([10, 11, 12, 13, 39])
                keyboard.type([39], [37])
                desk.wait_until(lambda: target.read_text().rstrip("\n") == "1234s", "сохранение после отказа")
                require(keyboard.source() == "us" and warning in cli("doctor"), "Язык или предупреждение")
                print("Xed — после AccessDenied сохранено 1234s, us", flush=True)
            finally:
                keyboard.x.XCloseDisplay(keyboard.display)
    finally:
        policy()
        if cli("status") != "Остановлен":
            cli("stop")
        cli("remove", "hotkeys", "switch")


def cinnamon(runtime, shell):
    env = dict(os.environ, XDG_SESSION_TYPE="wayland", WAYLAND_DISPLAY="wayland-0", GDK_BACKEND="wayland")
    env.pop("DISPLAY")
    address = env["DBUS_SESSION_BUS_ADDRESS"]
    require(address == f"unix:path={runtime}/session.sock", "Чужая шина D-Bus")
    config = Path("session.conf")
    original = config.read_text()
    read, write = "GetInputSources", "ActivateInputSourceIndex"

    def policy(deny=None):
        # Only the daemon spawned by cinnamon_desktop uses this temporary configuration.
        rule = (f'<deny send_destination="org.Cinnamon" send_interface="org.Cinnamon" '
                f'send_member="{deny}"/>') if deny else ""
        config.write_text(original.replace("</policy>", rule + "</policy>"))
        sp.run(["busctl", "--address=" + address, "call", "org.freedesktop.DBus",
                "/org/freedesktop/DBus", "org.freedesktop.DBus", "ReloadConfig"],
               check=True, timeout=4)

    def call(method, *args, denied=False):
        result = sp.run(["dbus-send", "--bus=" + address, "--print-reply", "--dest=org.Cinnamon",
                         "/org/Cinnamon", "org.Cinnamon." + method, *args],
                        capture_output=True, text=True, timeout=4)
        if denied:
            require(result.returncode != 0 and "org.freedesktop.DBus.Error.AccessDenied" in result.stderr,
                    method + " — ожидался AccessDenied, получено " + result.stderr)
            print("D-Bus —", method, "AccessDenied", flush=True)
        else:
            require(result.returncode == 0, result.stderr)

    def inspect(source):
        lang = {"us": "EN", "ru": "RU"}[source]
        require(desk.cinnamon_source() == source, "Исходная раскладка")
        text = doctor(env, "Wayland · Cinnamon", "Активная раскладка — " + lang,
                      "запрос смены EN ↔ RU", "Право на смену не проверялось", "подключённом редакторе GTK 3")
        require(desk.cinnamon_source() == source, "doctor сменил источник")
        return text

    rows = desk.bus_call("session", "org.Cinnamon", "/org/Cinnamon", read)
    indices = {row[1]: "int32:" + str(row[2]) for row in rows if row[0] == "xkb"}
    initial = inspect("us")
    try:
        policy(write)
        call(write, indices["ru"], denied=True)
        require(inspect("us") == initial, "Диагностика прав записи без пробной смены")
        policy(read)
        call(read, denied=True)
        text = doctor(env, "Wayland · Cinnamon", "отказано в доступе", "переключение недоступно")
        require("Активная раскладка" not in text, "Служба не подтвердила раскладку")
    finally:
        policy()
    require(desk.cinnamon_source() == "us", "После отказа изменился источник")
    for source in ("ru", "us"):
        call(write, indices[source])
        desk.wait_until(lambda: desk.cinnamon_source() == source, "Источник " + source)
        inspect(source)
    doctor(dict(env, DBUS_SESSION_BUS_ADDRESS=f"unix:path={runtime}/missing.sock"),
           "шина D-Bus недоступна", "переключение недоступно")
    doctor(dict(env, XDG_CURRENT_DESKTOP="Other"), "Wayland", "только в Cinnamon")
    for headless in (True, False):
        check_switch(env, policy, write, headless)
    type_after_denial(env, shell, policy, write)
    if args.xwayland:
        xwayland(env, runtime)
    require(desk.cinnamon_source() == "us", "Исходная раскладка не восстановлена")


def main():
    if args.editor:
        editor()
        return
    if args.workspace:
        runtime = desk.ensure_desktop(args.workspace)
        if args.cinnamon:
            with desk.cinnamon_desktop(runtime) as shell:
                cinnamon(runtime, shell)
        else:
            x11(runtime)
        return
    with tempfile.TemporaryDirectory(prefix="layout-permissions-") as tmp:
        result = doctor(dict(HOME=tmp, PATH="/usr/bin:/bin", LANG="C.UTF-8"))
        require(result == "Профиль исправен · нет графической сессии\nОстановлен\n",
                "Изменён вывод без дисплея")
    for wayland in (False, True):
        with tempfile.TemporaryDirectory(prefix="layout-permissions-") as tmp:
            extra = ["--xwayland"] if wayland and args.xwayland else []
            desk.isolated(Path(tmp).resolve(), binary, wayland, script=__file__, timeout=55, extra=extra)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--xwayland", action="store_true", help="Проверить также Xwayland, нужен xauth")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--editor", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--cinnamon", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError, KeyError, ValueError) as error:
        sys.exit(f"Проверка прервана — {error}")
