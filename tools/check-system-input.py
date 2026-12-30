"""A real private IBus daemon, unmodified clients opened BEFORE the switcher."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import re
import runpy
import subprocess as sp
import sys
import tempfile
import time
from urllib.parse import unquote

apps = runpy.run_path(str(Path(__file__).with_name("check-apps.py")))
desk, need = apps["X"], apps["need"]
wait = desk["wait_until"]
ENGINE = "layout-switcher-ru-en"
DEFAULT = "xkb:us::eng"
SAMPLE = apps["GHBDTN"] + [65]


def client(app, mode):
    if app in ("xed", "firefox"):
        cmd, target = apps["command"](app, mode)
        if app == "firefox":
            page = Path("local.html")
            page.write_text(page.read_text().replace('spellcheck="false"', 'spellcheck="true"'))
        return cmd, target
    if app == "chromium":
        page = Path("local.html").resolve()
        page.write_text("""<!doctype html><meta charset="utf-8"><title>layout-test:</title>
<textarea autofocus oninput="document.title='layout-test:'+encodeURIComponent(this.value)"></textarea>""")
        return ["chromium", "--user-data-dir=" + str(Path(os.environ["XDG_RUNTIME_DIR"]) / "c"),
                "--disable-background-networking", "--no-first-run", "--disable-sync",
                "--no-default-browser-check", "--disable-gpu", "--disable-extensions",
                "--ozone-platform=" + mode, "--host-resolver-rules=MAP * ~NOTFOUND", page.as_uri()], page
    target = Path("value")
    # Write only the synthetic field contents in this disposable workspace.
    code = """
import gi
gi.require_version("Gtk","3.0")
from gi.repository import Gtk
from pathlib import Path
w=Gtk.Window(title="layout-test synthetic")
w.set_default_size(360,120)
b=Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
w.add(b)
for i in range(3):
    e=Gtk.Entry()
    if i==1:
        e.set_visibility(False)
        e.set_input_purpose(Gtk.InputPurpose.PASSWORD)
    e.connect("changed", lambda item,n=i:Path("value"+str(n)).write_text(item.get_text()))
    b.pack_start(e,True,True,0)
w.show_all()
Gtk.main()
"""
    return [sys.executable, "-BI", "-c", code], target


def check(args):
    runtime = desk["ensure_desktop"](args.workspace)
    mode = "wayland" if args.cinnamon else "x11"
    os.environ.update(PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing",
                      NO_AT_BRIDGE="1", GIO_USE_VFS="local", GSETTINGS_BACKEND="memory")
    with ExitStack() as stack:
        shell = None
        if args.cinnamon:
            shell = stack.enter_context(desk["cinnamon_desktop"](runtime))
        else:
            for kind in ("session", "system"):
                stack.enter_context(desk["private_bus"](runtime, kind))
        sock = runtime / "ibus-test"
        env = dict(os.environ, GDK_BACKEND=mode, XDG_SESSION_TYPE=mode,
                   IBUS_ADDRESS="unix:path=" + str(sock), MOZ_ENABLE_WAYLAND=str(int(args.cinnamon)),
                   MOZ_CRASHREPORTER_DISABLE="1")
        if shell:
            env.pop("DISPLAY", None)
            env["WAYLAND_DISPLAY"] = "wayland-0"
        if args.default_im:
            env.pop("GTK_IM_MODULE", None)
        else:
            env["GTK_IM_MODULE"] = "ibus"
        ibus = stack.enter_context(desk["process"](["ibus-daemon", "--single", "--emoji-extension=disable",
                                  "--address=" + env["IBUS_ADDRESS"], "--cache=none"], env=env))
        wait(lambda: sock.is_socket() and ibus.poll() is None, "изолированная шина IBus")
        time.sleep(.65)

        def engine():
            return sp.run(["ibus", "engine"], env=env, text=True, capture_output=True, timeout=3).stdout.strip()

        def cli(*a):
            return sp.check_output([args.binary, *a], env=env, text=True, timeout=5).strip()

        def choose(name):
            # The ibus CLI also runs setxkbmap. Use the actual IBus API
            # here, including when there is no Xwayland display.
            code = ("import gi,sys;gi.require_version('IBus','1.0');from gi.repository import IBus;"
                    "IBus.init();b=IBus.Bus.new();sys.exit(not b.set_global_engine(sys.argv[1]))")
            sp.run([sys.executable, "-BI", "-c", code, name], env=env, check=True, timeout=5)

        choose(DEFAULT)
        wait(lambda: engine() == DEFAULT, "исходный метод")
        sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
        if args.app == "chromium":
            # Chrome requires a very short absolute path for SingletonSocket.
            env["TMPDIR"] = stack.enter_context(tempfile.TemporaryDirectory(
                dir="/tmp/opencode", prefix="layout-ibus-"))
        cmd, target = client(args.app, mode)
        if args.app in ("firefox", "chromium"):
            page = Path("local.html")
            page.write_text(page.read_text() + """
<input type="password" autocomplete="off" oninput="document.title='layout-test:'+(this.value==='ghbdtn '?'untouched':'other')">
<textarea oninput="document.title='layout-test:'+encodeURIComponent(this.value)"></textarea>""")
        log = Path("client.log")
        app = stack.enter_context(apps["launched"](cmd, dict(env, WAYLAND_DEBUG="client") if shell else env, log))
        k = apps["Keyboard"](app, shell, log)
        stack.callback(k.x.XCloseDisplay, k.display)
        wait(k.focused, "окно тестового клиента")
        time.sleep(.7)
        k.prepare(0)
        need(cli("get", "system-input") == "false" and cli("status") == "Остановлен", "профиль занят")
        service = stack.enter_context(desk["process"]([args.binary, "--serve-headless" if args.headless else "--serve"], env=env))
        wait(lambda: str(service.pid) in cli("status"), "служба")
        need(engine() == DEFAULT, "неявная активация")
        cli("set", "system-input", "true")
        wait(lambda: "IBus подключён" in cli("status") and engine() == ENGINE, "подключение IBus")
        time.sleep(.32)

        def verify(text, lang, field=0):
            time.sleep(.36)
            need(k.focused(), "потерян фокус")
            layout = k.source()
            if args.app == "xed":
                k.type([39], [37])
                time.sleep(.25)
                actual = target.read_text().removesuffix("\n")
            elif args.app == "entry":
                actual = Path("value" + str(field)).read_text()
            else:
                marker = re.search(r"layout-test:([a-zA-Z0-9%]*)", k.title)
                need(marker, "неизвестное поле")
                actual = unquote(marker[1])
            print(args.app, mode, "default" if args.default_im else "ibus", repr(actual), layout, flush=True)
            need((actual, layout) == (text, lang), "неточное исправление или раскладка")

        def clean():
            k.prepare(0)
            k.type([38], [37])
            k.type([22])

        def restore():
            wait(lambda: engine() == DEFAULT, "возврат прежнего метода")
            time.sleep(.3)
            need(engine() == DEFAULT, "метод изменился при отключении фабрики")

        if args.app == "entry":
            k.type([23])
            k.type(SAMPLE)
            verify("ghbdtn ", "us", 1)
            k.type([23])
            k.type(SAMPLE)
            verify("привет ", "ru", 2)
            k.type([30], [37, 64])
            verify("ghbdtn ", "us", 2)
        else:
            k.type(SAMPLE)
            verify("привет ", "ru")
        if args.app in ("firefox", "chromium"):
            k.prepare(0)
            k.type([23])
            k.type(SAMPLE)
            verify("untouched", "us")
            k.type([23])
            k.type([38, 56, 54, 22, 53, 10, 65])
            verify("abx1 ", "us")
            cli("pause")
            k.type(SAMPLE)
            verify("abx1 ghbdtn ", "us")
            cli("resume")
            k.type(SAMPLE)
            verify("abx1 ghbdtn привет ", "ru")
        if args.app == "xed":
            clean()
            cli("pause")
            k.type(SAMPLE)
            verify("ghbdtn ", "us")
            cli("resume")
            clean()
            cli("put", "exceptions", "xed", "all")
            k.type(SAMPLE)
            verify("ghbdtn ", "us")
            cli("remove", "exceptions", "xed")
            cli("set", "system-input", "false")
            restore()
            clean()
            k.type(SAMPLE)
            verify("ghbdtn ", "us")
            cli("set", "system-input", "true")
            wait(lambda: "IBus подключён" in cli("status"), "повторное включение")
        if args.crash:
            service.kill()
        elif args.other:
            choose("xkb:ru::rus")
            wait(lambda: "переключён пользователем" in cli("status"), "смена метода")
            cli("stop")
        else:
            cli("stop")
        service.wait(timeout=4)
        if args.other:
            time.sleep(.5)
            need(engine() == "xkb:ru::rus", "выбор пользователя перезаписан")
        else:
            restore()
        print("Выбор метода после выхода проверен", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--app", choices=["xed", "entry", "firefox", "chromium"], default="xed")
    for option in ("cinnamon", "default-im", "headless", "crash", "other"):
        parser.add_argument("--" + option, action="store_true")
    args = parser.parse_args()
    args.binary = args.binary.resolve(strict=True)
    if args.workspace:
        check(args)
        return
    extra = ["--app", args.app]
    for option in ("default_im", "headless", "crash", "other"):
        if getattr(args, option):
            extra.append("--" + option.replace("_", "-"))
    with tempfile.TemporaryDirectory(prefix="layout-ibus-") as root:
        desk["isolated"](Path(root), args.binary, args.cinnamon, script=__file__, extra=extra, timeout=65)


if __name__ == "__main__":
    main()
