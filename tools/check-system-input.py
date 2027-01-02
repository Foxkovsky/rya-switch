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
    if app in ("chromium", "composer"):
        page = Path("local.html").resolve()
        # A local contenteditable is a separate client case, never proof of
        # compatibility with the actual signed-in Codex editor.
        field = (r"""<div role="textbox" contenteditable="true" autofocus
oninput="document.title='layout-test:'+encodeURIComponent(this.textContent.replaceAll('\u00a0',' '))"></div>"""
                 if app == "composer" else
                 """<textarea autofocus oninput="document.title='layout-test:'+encodeURIComponent(this.value)"></textarea>""")
        page.write_text('<!doctype html><meta charset="utf-8"><title>layout-test:</title>' + field)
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


def session(stack, runtime, cinnamon):
    """Use one daemon per private display, including the compositor itself."""
    address = runtime / "ibus.qa"
    os.environ["IBUS_ADDRESS_FILE"] = str(address)
    os.environ.pop("IBUS_ADDRESS", None)
    if cinnamon:
        # Cinnamon replaces any existing daemon at login. Starting a second
        # one after the shell races that replacement and can split clients.
        # A long, escaped HOME can exceed Qt's Unix socket path limit.
        # Keep the daemon's cache inside this private, short runtime.
        cache = os.environ["XDG_CACHE_HOME"]
        os.environ["XDG_CACHE_HOME"] = str(runtime)
        try:
            shell = stack.enter_context(desk["cinnamon_desktop"](runtime))
        finally:
            os.environ["XDG_CACHE_HOME"] = cache
        env = dict(os.environ, GDK_BACKEND="wayland", XDG_SESSION_TYPE="wayland",
                   WAYLAND_DISPLAY="wayland-0")
        env.pop("DISPLAY", None)
        wait(lambda: address.is_file() and shell.poll() is None, "IBus Cinnamon")
    else:
        shell = None
        for kind in ("session", "system"):
            stack.enter_context(desk["private_bus"](runtime, kind))
        sock = runtime / "ibus-test"
        env = dict(os.environ, GDK_BACKEND="x11", XDG_SESSION_TYPE="x11",
                   IBUS_ADDRESS="unix:path=" + str(sock))
        daemon = stack.enter_context(desk["process"]([
            "ibus-daemon", "--single", "--emoji-extension=disable", "--cache=none",
            "--address=" + env["IBUS_ADDRESS"]], env=env))
        wait(lambda: sock.is_socket() and address.is_file() and daemon.poll() is None,
             "изолированная шина IBus")
    wait(lambda: sp.run(["ibus", "list-engine"], env=env, text=True, capture_output=True,
                        timeout=3).stdout.find(DEFAULT) >= 0, "движок XKB")
    return shell, env


def check_prose(k, clear, check, *, undo=False):
    # Actual key positions on US and RU. Switch manually before "codex".
    clear(1)
    k.type([52, 65, 43, 41, 59, 44, 57, 41, 60, 65, 40, 65])
    time.sleep(.35)
    k.prepare(0)
    k.type([54, 32, 40, 26, 53, 65, 56, 65])
    check("Короткое слово после Codex", "я работаю в codex и ", "ru")
    if undo:
        k.type([30], [37, 64])
        check("Отмена короткого слова", "я работаю в codex b ", "us")
    clear(0)
    k.type([44, 57, 65])
    check("Начало фразы", "от ", "ru")
    for keys, expected, original in [([48], '"от"', "ЭотЭ"), ([59, 59], "«от»!", "ББотЮЮ!")]:
        clear(1)
        k.type(keys, [50])
        k.type([44, 57])
        k.type([48] if len(keys) == 1 else [60, 60], [50])
        if original.endswith("!"):
            k.type([10], [50])
        k.type([65])
        check("Кавычки", expected + " ", "ru")
        if undo:
            k.type([30], [37, 64])
            check("Отмена кавычек", original + " ", "ru")
    clear(0)
    k.type([33, 46, 38, 57, 65, 56, 65])
    check("Английский текст", "plan b ", "us")
    for keys, name in [([27, 30, 39, 28], "rust"),
                       ([32, 33, 26, 57, 54, 32, 40, 26], "opencode"),
                       ([40, 26, 26, 33, 39, 26, 26, 45], "deepseek")]:
        clear(1)
        k.type(keys + [65])
        check("Название " + name, name + " ", "us")
    for keys, typed, result in [
            ([41, 65, 57, 26, 57, 65], "f nen ", "а тут "),
            ([41, 65, 28, 26, 39, 28, 65], "f test ", "f test "),
            ([56, 65, 27, 41, 27, 65], "b rfr ", "и как "),
            ([56, 65, 44, 29, 44, 65], "b jyj ", "и оно "),
            ([40, 65, 27, 44, 46, 28, 27, 54, 28, 65], "d rjltrct ", "в кодексе "),
            ([56, 65, 28, 26, 39, 28, 65], "b test ", "b test ")]:
        clear(0)
        k.type(keys)
        check("Начальная буква " + typed, result, "ru" if result != typed else "us")
        if undo and result != typed:
            k.type([30], [37, 64])
            check("Отмена пары", typed, "us")
    if undo:
        clear(0)
        k.type([56, 65])
        if k.compositor:
            k.type([65], [133])  # Super+Space
            wait(lambda: k.source() == "ru", "Super+Space после b")
        # Also align the outer Xvfb keyboard after Cinnamon switched.
        k.prepare(1)
        k.type([27, 41, 27, 65])
        check("Продолжение на русском после b", "и как ", "ru")
        k.type([30], [37, 64])
        check("Отмена только начальной буквы", "b как ", "ru")
    clear(1)
    k.type([48], [50])
    k.type([52, 65, 29, 41, 42, 56, 31, 26, 65, 40, 65, 27, 41, 40, 39, 53, 27, 41, 34])
    k.type([48], [50])
    if undo:
        k.type([65])
        check("Фраза в кавычках", '"я напишу в кавычках" ', "ru")
        k.type([30], [37, 64])
        check("Отмена кавычек вокруг фразы", "Эя напишу в кавычкахЭ ", "ru")
    else:
        check("Закрытая цитата без пробела", '"я напишу в кавычках"', "ru")


def check_punctuation(k, clear, verify, app):
    # Key positions on the physical US board. Shift applies only to the
    # second list. The period is on the slash key in the Russian layout.
    word = apps["GHBDTN"]
    for group, keys, shifted, typed, expected in [
            (0, word + [59], [], "ghbdtn,", "привет,"),
            (0, word + [60], [], "ghbdtn.", "привет."),
            (0, word, [61, 10], "ghbdtn?!", "привет?!"),
            (0, word + [60] * 3, [], "ghbdtn...", "привет..."),
            (0, word, [47], "ghbdtn:", "привет:"),
            (0, word + [47], [], "ghbdtn;", "привет;"),
            (1, apps["HELLO"] + [61], [], "руддщ.", "hello."),
            (1, apps["HELLO"], [10], "руддщ!", "hello!"),
            (0, [34, 45, 28, 59, 59], [], "[kt,,", "хлеб,"),
            (0, [43, 41, 59, 44, 57, 41, 28, 57], [10], "hf,jnftn!", "работает!"),
            (0, word + [60, 54, 32, 58], [], "ghbdtn.com", "ghbdtn.com"),
            (0, apps["HELLO"] + [59], [], "hello,", "hello,")]:
        clear(group)
        k.type(keys)
        if shifted:
            k.type(shifted, [50])
        k.type([65])
        before, after = ("us", "ru") if group == 0 else ("ru", "us")
        verify(expected + " ", after if typed != expected else before)
        if app == "entry" and typed != expected:
            k.type([30], [37, 64])  # Ctrl+Alt+U
            verify(typed + " ", before)
    if app == "entry" or k.compositor:
        # A punctuated draft can end without a space. The timeout must
        # still leave an unfinished plain word alone.
        for keys, expected, lang in [(word + [60], "привет.", "ru"),
                                     (word, "ghbdtn", "us")]:
            clear()
            k.type(keys)
            time.sleep(1.2)
            verify(expected, lang)
            if app == "entry" and lang == "ru":
                k.type([30], [37, 64])
                verify("ghbdtn.", "us")
    if app == "entry":
        clear()
        k.type(word + [60, 36])
        verify("привет.", "ru")
        # A move to the next (password) field cancels a delayed correction.
        clear()
        k.type(word + [60, 23])
        time.sleep(1.2)
        verify("ghbdtn.", "us")
        need(not Path("value1").exists(), "запись в соседнее поле пароля")
    elif k.compositor:
        # The local page has no form, network or submit handler. Require
        # explicit focus on its textarea before exercising Return.
        clear()
        k.type([23])
        wait(lambda: k.focused() and "layout-test:textarea" in k.title, "тестовая textarea")
        k.type(word + [60, 36])
        verify("привет.\n", "ru")


def check(args):
    runtime = desk["ensure_desktop"](args.workspace)
    mode = "wayland" if args.cinnamon else "x11"
    os.environ.update(PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing",
                      NO_AT_BRIDGE="1", GIO_USE_VFS="local", GSETTINGS_BACKEND="memory")
    with ExitStack() as stack:
        shell, env = session(stack, runtime, args.cinnamon)
        env.update(MOZ_ENABLE_WAYLAND=str(int(args.cinnamon)), MOZ_CRASHREPORTER_DISABLE="1")
        if args.default_im:
            env.pop("GTK_IM_MODULE", None)
        else:
            env["GTK_IM_MODULE"] = "ibus"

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
        if args.app in ("chromium", "composer"):
            # Chrome requires a very short absolute path for SingletonSocket.
            env["TMPDIR"] = stack.enter_context(tempfile.TemporaryDirectory(
                dir="/tmp/opencode", prefix="layout-ibus-"))
        cmd, target = client(args.app, mode)
        browser = args.app in ("firefox", "chromium", "composer")
        if browser and args.punctuation:
            page = Path("local.html")
            page.write_text(page.read_text() + """
<textarea onfocus="document.title='layout-test:textarea'"
          oninput="document.title='layout-test:'+encodeURIComponent(this.value)"></textarea>""")
        elif browser:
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
                until = time.monotonic() + 2
                while True:
                    # encodeURIComponent leaves e.g. '.' and '!' unescaped.
                    marker = re.search(r"layout-test:([a-zA-Z0-9%_.!~*'()-]*)", k.title)
                    need(marker, "неизвестное поле")
                    actual = unquote(marker[1])
                    if (actual, layout) == (text, lang) or time.monotonic() >= until:
                        break
                    time.sleep(.08)
                    need(k.focused(), "потерян фокус")
                    layout = k.source()
            print(args.app, mode, "default" if args.default_im else "ibus", repr(actual), layout, flush=True)
            need((actual, layout) == (text, lang), "неточное исправление или раскладка")

        def clean(group=0):
            k.prepare(group)
            k.type([38], [37])
            k.type([22])

        def restore():
            wait(lambda: engine() == DEFAULT, "возврат прежнего метода")
            time.sleep(.3)
            need(engine() == DEFAULT, "метод изменился при отключении фабрики")

        if args.punctuation:
            check_punctuation(k, clean, verify, args.app)
        elif args.app == "entry":
            k.type([23])
            k.type(SAMPLE)
            verify("ghbdtn ", "us", 1)
            k.type([23])
            k.type(SAMPLE)
            verify("привет ", "ru", 2)
            k.type([30], [37, 64])
            verify("ghbdtn ", "us", 2)
            # [kt, uses the keys Х and Б at both ends of хлеб.
            clean()
            k.type([34, 45, 28, 59, 65])
            verify("хлеб ", "ru", 2)
            k.type([30], [37, 64])
            verify("[kt, ", "us", 2)
            check_prose(k, clean, lambda _, text, lang: verify(text, lang, 2), undo=True)
            if shell:
                # Reverse an automatic switch via Cinnamon's own shortcut,
                # before the daemon necessarily sees its GetInputSources reply.
                clean()
                k.type(SAMPLE)
                wait(lambda: k.source() == "ru", "автопереход на RU")
                k.type([65], [133])  # Super+Space
                wait(lambda: k.source() == "us", "возврат на EN по Super+Space")
                verify("привет ", "us", 2)
                status = cli("status")
                need(engine() == ENGINE and "IBus подключён" in status
                     and "Cinnamon не подтвердил" not in status, "Super+Space: " + status)
        else:
            k.type(SAMPLE)
            verify("привет ", "ru")
        if browser and not args.punctuation:
            k.prepare(1)
            k.type(apps["HELLO"] + [65])
            verify("привет hello ", "us")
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
    parser.add_argument("--app", choices=["xed", "entry", "firefox", "chromium", "composer"], default="xed")
    parser.add_argument("--punctuation", action="store_true",
                        help="Проверить окончание слова со знаками препинания в entry или composer")
    for option in ("cinnamon", "default-im", "headless", "crash", "other"):
        parser.add_argument("--" + option, action="store_true")
    args = parser.parse_args()
    if args.punctuation and args.app not in ("entry", "composer"):
        parser.error("--punctuation требует --app entry или --app composer")
    args.binary = args.binary.resolve(strict=True)
    if args.workspace:
        check(args)
        return
    extra = ["--app", args.app]
    for option in ("default_im", "headless", "crash", "other", "punctuation"):
        if getattr(args, option):
            extra.append("--" + option.replace("_", "-"))
    with tempfile.TemporaryDirectory(prefix="layout-ibus-") as root:
        desk["isolated"](Path(root), args.binary, args.cinnamon, script=__file__, extra=extra, timeout=65)


if __name__ == "__main__":
    main()
