"""Test ordinary Qt windows opened before IBus activation.

Requires PyQt5 (--qt 5) or PySide6 (--qt 6). --default-im tests the
Cinnamon text-input path for Wayland Qt 6 and a bypass control elsewhere.
"""
import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import time


test = runpy.run_path(str(Path(__file__).with_name("check-system-input.py")))
apps, desk, need = test["apps"], test["desk"], test["need"]
wait, ENGINE, DEFAULT = test["wait"], test["ENGINE"], test["DEFAULT"]
STATE = Path("qt-state.json")


def qt_client(version):
    # Ordinary Qt widgets. Only report synthetic input in this disposable
    # profile. Never copy or log even the synthetic password value.
    code = """
import json
from pathlib import Path
import sys
if sys.argv[1] == "6":
    from PySide6.QtCore import qVersion
    from PySide6.QtWidgets import QApplication, QLineEdit, QTextEdit, QVBoxLayout, QWidget
else:
    from PyQt5.QtCore import qVersion
    from PyQt5.QtWidgets import QApplication, QLineEdit, QTextEdit, QVBoxLayout, QWidget

app = QApplication(["layout-test"])
window = QWidget()
window.setWindowTitle("layout-test Qt")
layout = QVBoxLayout(window)
entry, hidden, document = QLineEdit(), QLineEdit(), QTextEdit()
hidden.setEchoMode(QLineEdit.EchoMode.Password)
fields = (entry, hidden, document)
for field in fields:
    layout.addWidget(field)


def report(*_):
    focus = next((i for i, field in enumerate(fields) if field.hasFocus()), None)
    sample = (qVersion(), app.platformName(), focus, entry.text(),
              hidden.text() == 'ghbdtn ', document.toPlainText())
    p = Path("qt-state.tmp")
    p.write_text(json.dumps(sample))
    p.replace("qt-state.json")


app.focusChanged.connect(report)
for field in fields:
    field.textChanged.connect(report)
window.show()
entry.setFocus()
report()
sys.exit(app.exec())
"""
    return ["/usr/bin/python3", "-BI", "-c", code, str(version)]


def exercise(k, cli, *, bypass=False, proxy=False):
    """The native VM also supplies this keyboard interface, without Xvfb."""
    def state():
        return json.loads(STATE.read_text())

    def focus(index):
        wait(lambda: k.focused() and STATE.is_file() and state()[2] == index, "фокус Qt")

    def verify(index, expected, layout, step):
        time.sleep(.45)
        focus(index)
        value, current = state()[index + 3], k.source()
        print(step, repr(value), current, flush=True)
        need((value, current) == (expected, layout), step + " — ввод или раскладка Qt")

    def clear():
        k.type([38], [37])
        k.type([22])

    sample = apps["GHBDTN"] + [65]
    focus(0)
    version, backend = state()[:2]
    print("Qt", version, backend, flush=True)
    k.prepare(0)
    k.type(sample)
    if bypass:
        verify(0, "ghbdtn ", "us", "Контроль без IBus")
        return
    # Without QT_IM_MODULE, Wayland Qt 6 composes through Cinnamon. A
    # pending letter is visible but is not in QLineEdit.text() until commit.
    following = [39, 65] if proxy else [39]
    suffix = " " if proxy else ""
    verify(0, "привет ", "ru", "QLineEdit EN → RU")
    k.type(following)
    # Nested Cinnamon receives the next key from the unchanged outer Xvfb.
    verify(0, "привет " + ("s" if k.compositor else "ы") + suffix, "ru", "Следующая S")
    clear()
    k.prepare(1)
    k.type(apps["HELLO"] + [65])
    verify(0, "hello ", "us", "QLineEdit RU → EN")
    k.type(following)
    verify(0, "hello " + ("ы" if k.compositor else "s") + suffix, "us", "Следующая S")
    k.prepare(0)
    clear()
    # QIBusInputContext has no reliable title. Explicit exclusions should
    # take precedence over both automatic and manual changes.
    cli("put", "exceptions", "title:layout-test", "all")
    k.type(apps["GHBDTN"])
    k.type([44], [37, 64])
    k.type([65])
    verify(0, "ghbdtn ", "us", "Исключение")
    cli("remove", "exceptions", "title:layout-test")
    clear()
    k.type(apps["GHBDTN"])
    k.type([23])
    focus(1)
    k.type(sample)
    verify(1, True, "us", "Пароль без изменений")
    need(state()[3] == "ghbdtn" and state()[5] == "", "Правка соседнего поля при смене фокуса")
    k.type([23])
    focus(2)
    k.type([38, 56, 54, 22, 53, 10, 65])
    verify(2, "abx1 ", "us", "Backspace")
    cli("pause")
    k.type(sample)
    verify(2, "abx1 ghbdtn ", "us", "Пауза")
    cli("resume")
    k.type(sample)
    verify(2, "abx1 ghbdtn привет ", "ru", "QTextEdit после паузы")
    if proxy:
        # There is no surrounding text for undo after a composition was
        # committed. Expiration must not split a word into two candidates.
        k.prepare(0)
        clear()
        k.type([38, 56, 54])
        time.sleep(1.2)
        k.type(sample)
        verify(2, "abcghbdtn ", "us", "Продолжение слова после тайм-аута")
    else:
        k.type([30], [37, 64])
        verify(2, "abx1 ghbdtn ghbdtn ", "us", "Ctrl+Alt+U")
    for group, keys, text, lang in [
            (0, apps["GHBDTN"] + [60, 65], "привет. ", "ru"),
            (1, apps["HELLO"] + [61, 65], "hello. ", "us"),
            (0, [41, 65, 57, 26, 57, 65], "а тут ", "ru"),
            (0, [41, 65, 28, 26, 39, 28, 65], "f test ", "us"),
            (1, [27, 30, 39, 28, 65], "rust ", "us")]:
        k.prepare(group)
        clear()
        k.type(keys)
        verify(2, text, lang, "QTextEdit · знаки препинания и короткие слова")
        if text == "а тут ":
            k.prepare(1)
            k.type([44, 29, 44, 65, 43, 41, 59, 44, 57, 41, 28, 57, 65])
            verify(2, "а тут оно работает ", "ru", "Продолжение вопроса")
        if text == "rust ":
            k.prepare(0)
            k.type([59, 39, 54, 57, 43, 39, 24, 65])
            verify(2, "rust быстрый ", "ru", "Обратная смена после rust")
    cli("learn", "zig")
    k.prepare(1)
    clear()
    k.type([52, 31, 42, 65])
    verify(2, "zig ", "us", "Личный словарь без перезапуска")
    cli("remove", "words", "zig")
    k.prepare(1)
    clear()
    k.type([52, 31, 42, 65])
    verify(2, "яшп ", "ru", "Удаление слова без перезапуска")
    k.prepare(0)
    clear()
    k.type(apps["GHBDTN"])
    k.type([44], [37, 64])
    verify(2, "привет", "ru", "Ctrl+Alt+J")


def check(args):
    runtime = desk["ensure_desktop"](args.workspace)
    os.environ.update(PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing",
                      NO_AT_BRIDGE="1", GIO_USE_VFS="local", GSETTINGS_BACKEND="memory")
    with ExitStack() as stack:
        shell, env = test["session"](stack, runtime, args.cinnamon)
        env.update(QT_QPA_PLATFORM="wayland" if shell else "xcb", XMODIFIERS="@im=ibus")
        if args.default_im:
            env.pop("QT_IM_MODULE", None)
        else:
            env["QT_IM_MODULE"] = "ibus"

        def engine():
            return sp.run(["ibus", "engine"], env=env, text=True, capture_output=True, timeout=3).stdout.strip()

        def cli(*command):
            return sp.check_output([args.binary, *command], env=env, text=True, timeout=5).strip()

        code = ("import gi,sys;gi.require_version('IBus','1.0');from gi.repository import IBus;"
                "IBus.init();b=IBus.Bus.new();sys.exit(not b.set_global_engine(sys.argv[1]))")
        sp.run(["/usr/bin/python3", "-BI", "-c", code, DEFAULT], env=env, check=True, timeout=5)
        wait(lambda: engine() == DEFAULT, "исходный метод")
        sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
        need(cli("get", "system-input") == "false" and cli("status") == "Остановлен", "профиль занят")
        log = Path("client.log")
        app = stack.enter_context(apps["launched"](qt_client(args.qt),
                                  dict(env, WAYLAND_DEBUG="client") if shell else env, log))
        k = apps["Keyboard"](app, shell, log)
        stack.callback(k.x.XCloseDisplay, k.display)
        wait(lambda: k.focused() and STATE.is_file(), "окно тестового клиента")
        need(json.loads(STATE.read_text())[1] == env["QT_QPA_PLATFORM"], "Неожиданная платформа Qt")
        libraries = Path(f"/proc/{app.pid}/maps").read_text()
        need("liblayout_switcher.so" not in libraries, "Неожиданно подключён модуль редактора")
        if not args.default_im:
            need("libibusplatforminputcontextplugin.so" in libraries, "Qt не загрузил модуль IBus")
        service = stack.enter_context(desk["process"]([args.binary, "--serve"], env=env))
        wait(lambda: str(service.pid) in cli("status"), "служба")
        need(engine() == DEFAULT, "неявная активация")
        cli("set", "system-input", "true")
        wait(lambda: "IBus подключён" in cli("status") and engine() == ENGINE, "подключение IBus")
        proxy = args.default_im and args.qt == "6" and args.cinnamon
        exercise(k, cli, bypass=args.default_im and not proxy, proxy=proxy)
        cli("stop")
        service.wait(timeout=5)
        wait(lambda: engine() == DEFAULT, "возврат прежнего метода")
        time.sleep(.3)
        need(engine() == DEFAULT, "метод изменился при отключении фабрики")
        print("Выбор метода после выхода проверен", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--qt", choices=["5", "6"], default="6")
    parser.add_argument("--cinnamon", action="store_true")
    parser.add_argument("--default-im", action="store_true", help="Контрольный запуск без QT_IM_MODULE")
    args = parser.parse_args()
    args.binary = args.binary.resolve(strict=True)
    if args.workspace:
        check(args)
        return
    extra = ["--qt", args.qt] + (["--default-im"] if args.default_im else [])
    with tempfile.TemporaryDirectory(prefix="layout-qt-") as root:
        desk["isolated"](Path(root), args.binary, args.cinnamon, script=__file__, extra=extra, timeout=65)


if __name__ == "__main__":
    main()
