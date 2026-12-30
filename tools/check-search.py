"""Confirm a synthetic selection with an isolated receiver on a private X11 desktop."""
import argparse
import os
from pathlib import Path
import re
import runpy
import subprocess as sp
import tempfile
import time
from urllib.parse import quote

desk = runpy.run_path(str(Path(__file__).with_name("check-editor.py")))
require, wait = desk["require"], desk["wait_until"]


def active(pid):
    xid = sp.run(["xdotool", "getactivewindow"], text=True, capture_output=True).stdout.strip()
    if not xid.isdigit():
        return False
    owner = sp.run(["xdotool", "getwindowpid", xid], text=True, capture_output=True)
    return owner.returncode == 0 and owner.stdout.strip() == str(pid)


def press(pid, *keys):
    for key in keys:
        require(active(pid), "Фокус покинул тестовое окно")
        sp.run(["xdotool", "key", "--delay", "45", key], check=True, timeout=3)
        time.sleep(.09)


def test(workspace, binary, super_s, all_targets=False):
    runtime = desk["ensure_desktop"](workspace)
    root = Path.cwd()
    extra = runpy.run_path(str(Path(__file__).with_name("check-search-targets.py"))) if all_targets else None
    stub = root / "xdg-open"
    stub.write_text('#!/bin/sh\n[ "$#" = 1 ] || exit 1\nprintf "%s\\n" "$1" >> "$TEST_RECEIVER"\n'
                    '[ ! -f "$TEST_RECEIVER.fail" ]\n')
    stub.chmod(0o700)
    receiver = root / "received"
    doc = root / "sample.txt"
    original = "before тест & 1 after\nlast line"
    doc.write_text(original)
    os.environ.update(GDK_BACKEND="x11", NO_AT_BRIDGE="1", GIO_USE_VFS="local",
                      TEST_RECEIVER=str(receiver), PATH=f"{root}:/usr/bin:/bin",
                      XDG_SESSION_TYPE="x11", GTK_IM_MODULE="simple", PULSE_SERVER=f"unix:{runtime}/none")

    def cli(*a):
        return sp.check_output([binary, *a], text=True, timeout=4).strip()

    def pid():
        m = re.search(r"PID (\d+)", cli("status"))
        return int(m[1]) if m else None

    with desk["private_bus"](runtime, "session"), desk["private_bus"](runtime, "system"):
        require(cli("status") == "Остановлен", "Нужен отдельный профиль")
        binding, combination = ("<Super>s", "Super_L+s") if super_s else (
            "<Control><Alt><Shift>j", "ctrl+alt+shift+j")
        cli("put", "hotkeys", "search", binding)
        cli("set", "search-engine", "wikipedia-ru")
        cli("set", "notifications", "false")
        observer = root / "focus.so"
        source = (extra or runpy.run_path(str(Path(__file__).with_name("check-controls.py"))))["OBSERVER"]
        sp.run(["cc", "-shared", "-fPIC", "-x", "c", "-", "-o", observer, "-l:libgtk-3.so.0"],
               input=source, text=True, timeout=12, check=True)
        trace = root / "connections"
        # No fallback to a real xdg-open, including the missing-handler test.
        if Path("/usr/bin/bwrap").is_file():
            (root / "bwrap").symlink_to("/usr/bin/bwrap")  # GTK image loader
        service_env = dict(os.environ, GTK_MODULES=str(observer), PATH=str(root))
        if extra:
            service_env["LD_PRELOAD"] = str(observer)
        # Capture addresses only. Never trace write/send payloads.
        with desk["process"](["/usr/bin/strace", "-qq", "-f", "-s", "0", "-e", "trace=connect,socket", "-o", trace,
                              binary, "--serve"], env=service_env, stdin=sp.PIPE, stdout=sp.PIPE) as tracer:
            os.set_blocking(tracer.stdout.fileno(), False)

            def activate(label):
                for _ in range(24):
                    lines = tracer.stdout.readlines()
                    if not lines:
                        time.sleep(.15)
                        continue
                    fields = lines[-1].decode().rstrip("\n").split("\t")
                    if fields[1] == "GtkEntry":
                        require(fields[-1] == "тест & 1", "Поле содержит другой фрагмент")
                    if fields[1] == "GtkButton" and fields[-1] == label:
                        press(service, "space")
                        return
                    press(service, "Tab")
                raise RuntimeError("Не найдена кнопка")
            try:
                wait(pid, "Процесс переключателя")
                service = pid()
                require(Path(f"/proc/{service}/exe").samefile(binary), "Чужой процесс")
                with desk["process"]([binary, "run", "--", "xed", "--standalone", doc],
                                     stdout=sp.DEVNULL, stderr=sp.DEVNULL) as editor:
                    wait(lambda: active(editor.pid), "Тестовый Xed")
                    time.sleep(.7)
                    if extra:
                        extra["exercise"](service, editor.pid, combination, cli,
                                          active, press, tracer, doc, original, receiver, stub)
                    else:
                        press(editor.pid, "ctrl+Home", "End", "x", "BackSpace", "ctrl+Home")
                        press(editor.pid, *(["Right"] * 7), *(["Shift+Right"] * 8))
                        require(not receiver.exists(), "Передача до открытия окна")
                        press(editor.pid, combination)
                        wait(lambda: active(service), "Поиск")
                        time.sleep(.4)
                        require(not receiver.exists(), "Передача без подтверждения")
                        activate("Очистить")
                        time.sleep(.25)
                        require(not receiver.exists(), "Передача при очистке")
                        press(service, "alt+F4")
                        wait(lambda: active(editor.pid), "Возврат к Xed")
                        # Check the whole document, including the text outside the selection.
                        # Xed may append one final newline when saving a new file.
                        def check_document():
                            press(editor.pid, "ctrl+s")
                            wait(lambda: doc.read_text().endswith("\n"), "Сохранение документа в Xed")
                            saved = doc.read_text().removesuffix("\n")
                            require(saved == original, f"После {binding} изменился тестовый документ — {saved!r}")

                        check_document()
                        # A multiline selection is not a valid single-line query.
                        # The bound chord must not replace it with a printable key.
                        press(editor.pid, "ctrl+a", combination)
                        time.sleep(.3)
                        require(active(editor.pid) and not receiver.exists(), "Поиск многострочного фрагмента")
                        check_document()
                        press(editor.pid, "ctrl+Home", *(["Right"] * 7), *(["Shift+Right"] * 8))
                        press(editor.pid, combination)
                        wait(lambda: active(service), "Поиск повторно")
                        time.sleep(.3)
                        activate("Искать в браузере")
                        wait(receiver.exists, "Подтверждённое обращение к тестовому получателю")
                        expected = "https://ru.wikipedia.org/w/index.php?search=" + quote("тест & 1")
                        require(receiver.read_text().splitlines() == [expected], "Получен другой фрагмент")
            finally:
                if pid():
                    cli("stop")
                tracer.wait(timeout=6)
        attempts = re.findall(r"\bAF_INET6?\b", trace.read_text())
        require(not attempts, "Обнаружена попытка сетевого подключения переключателя")
        if not extra:
            print(f"Xed · {binding} · очистка, отказ для двух строк, повтор и подтверждение. "
                  "Документ сохранён без изменений. Получен один точный URL.")
        print("Подменённый xdg-open. В процессе переключателя и его потомках 0 вызовов connect к IP.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--super-s", action="store_true", help="Проверить Super+S в изолированном X11")
    parser.add_argument("--all", action="store_true", help="Все получатели, отказы и автоматический поиск")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.workspace:
        test(args.workspace, args.binary.resolve(strict=True), args.super_s, args.all)
    else:
        with tempfile.TemporaryDirectory(prefix="layout-receiver-") as tmp:
            desk["isolated"](Path(tmp), args.binary.resolve(strict=True), False, script=__file__,
                             extra=(["--super-s"] if args.super_s else []) + (["--all"] if args.all else []),
                             timeout=150 if args.all else 40)
