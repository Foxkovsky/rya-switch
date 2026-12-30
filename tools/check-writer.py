"""Writer through a private local UNO pipe, with X11 or nested Cinnamon Wayland."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import sys
import tempfile
import time
from xml.etree import ElementTree as ET
import zipfile


APPS = runpy.run_path(str(Path(__file__).with_name("check-apps.py")))
X = APPS["X"]
need, wait = X["require"], X["wait_until"]
CHORD = [37, 50, 64]


def saved(target):
    try:
        with zipfile.ZipFile(target) as file:
            doc = ET.fromstring(file.read("content.xml"))
        paragraphs = doc.findall(".//{*}text/{*}p")
        return "\n".join("".join(p.itertext()) for p in paragraphs)
    except (OSError, zipfile.BadZipFile, KeyError, ET.ParseError):
        return None


def exercise(k, target, cli):
    def save(label, expected, group):
        need(k.source() == group, "Источник перед сохранением " + label)
        before = target.stat().st_mtime_ns
        k.type([39], [37])
        wait(lambda: target.exists() and target.stat().st_mtime_ns != before
             and saved(target) is not None, label + " / сохранение")
        need(saved(target) == expected, f"{label} / {saved(target)!r}, ожидалось {expected!r}")
        need(k.source() == group, "Смена источника после сохранения")
        print("Writer", label, repr(saved(target)), group, flush=True)
        time.sleep(.2)

    def fresh(group):
        k.prepare(group)
        k.type([38], [37])
        k.type([22])

    wait(k.focused, "окно Writer")
    time.sleep(.5)
    k.prepare(0)
    k.type([10, 11, 12, 13])
    k.type([113] * 4, [50])
    k.type([54], [37])
    k.type([22])
    if hasattr(k, "x") and not k.compositor:
        APPS["interrupt_early"](k)
        k.type([55], [37])
        save("прерывание + вставка", "ghbdtn1234", "us")
        fresh(0)
    APPS["early_word"](k, save)
    fresh(0)
    k.type(APPS["GHBDTN"])
    wait(lambda: k.source() == "ru", "ранняя замена перед отменой")
    time.sleep(.2)
    k.type([65])
    k.type([45], CHORD)
    wait(lambda: k.source() == "us", "возврат после ранней замены")
    save("отмена ранней замены с пробелом", "ghbdtn ", "us")
    fresh(0)
    k.type(APPS["GHBDTN"] + [22, 57, 65], fast=True)
    wait(lambda: k.source() == "ru", "быстрое исправление после удаления")
    save("быстрый ввод", "привет ", "ru")
    for group, codes, original, converted in (
        (0, APPS["GHBDTN"], "ghbdtn", "привет"),
        (1, APPS["HELLO"], "руддщ", "hello"),
    ):
        start, end = ("us", "ru") if group == 0 else ("ru", "us")
        fresh(group)
        k.type(codes + [65])
        wait(lambda: k.source() == end, "автоматическая смена " + end)
        nested = bool(getattr(k, "compositor", None))
        k.type([39])  # Physical S in the new group, without forcing a switch.
        following = "ы" if (start if nested else end) == "ru" else "s"
        save("auto + S", converted + " " + following, end)

        fresh(group)
        k.type(codes + [65])
        wait(lambda: k.source() == end, "смена перед отменой")
        k.type([45], CHORD)
        wait(lambda: k.source() == start, "возврат раскладки")
        save("undo", original + " ", start)
    if nested:
        print("Во вложенном Cinnamon XTest передаёт следующую клавишу в группе внешнего Xvfb.", flush=True)

    fresh(0)
    k.type(APPS["GHBDTN"])
    k.type([44], CHORD)
    wait(lambda: k.source() == "ru", "правка слова")
    save("word", "привет", "ru")

    fresh(0)
    k.type([10, *APPS["GHBDTN"], 11, 113])
    k.type([113] * 6, [50])
    k.type([44], CHORD)
    wait(lambda: k.source() == "ru", "правка выделения")
    save("selection", "1привет2", "ru")

    fresh(0)
    k.type(APPS["GHBDTN"])
    k.type([113] * 6, [50])
    k.type([44], CHORD)
    wait(lambda: k.source() == "ru", "правка перед отменой")
    k.type([45], CHORD)
    wait(lambda: k.source() == "us", "отмена правки выделения")
    k.type([55], [37])  # Ctrl+V replaces the restored selection only.
    save("selection undo + clipboard", "1234", "us")

    for step in ("pause", "excluded", "stop"):
        fresh(0)
        if step == "pause":
            cli("pause")
        elif step == "excluded":
            cli("put", "exceptions", "libreoffice", "all")
        else:
            cli("stop")
        k.type([10, 65, *APPS["GHBDTN"], 65])
        save(step, "1 ghbdtn ", "us")
        if step == "pause":
            cli("resume")
        elif step == "excluded":
            cli("remove", "exceptions", "libreoffice")


def run_test(binary: Path, runtime: Path, shell, keyboard_factory):
    """Run only inside a dedicated test desktop with private D-Bus and user directories."""
    binary = binary.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="layout-writer-", dir=Path.cwd()) as temp:
        root = Path(temp)
        if not (binary.parent / "integrations/writer.py").is_file():
            script = Path(__file__).resolve().parents[1] / "src/integrations/writer.py"
            need(script.is_file(), "Нет сценария подключения Writer")
            (root / "integrations").mkdir()
            shutil.copyfile(script, root / "integrations/writer.py")
            binary = Path(shutil.copy2(binary, root / "layout-switcher"))
        session(binary, runtime, shell, keyboard_factory, root)


def session(binary, runtime, shell, keyboard_factory, root):
    mode = "wayland" if shell else "x11"
    env = dict(os.environ, GDK_BACKEND=mode, XDG_SESSION_TYPE=mode,
               XDG_CONFIG_HOME=str(root / "config"), PYTHONDONTWRITEBYTECODE="1",
               PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing")
    if shell:
        env.pop("DISPLAY", None)
        env.setdefault("WAYLAND_DISPLAY", "wayland-0")

    def cli(*args):
        return sp.check_output([binary, *args], env=env, text=True, timeout=6).strip()

    need(cli("status") == "Остановлен", "Профиль занят")
    target = root / (APPS["MARK"] + ".odt")
    APPS["write_odt"](target)
    trace = root / "writer.log"
    print(cli("--version"), mode, flush=True)
    cli("start", "--headless")
    try:
        command = [binary, "open", "writer", target]
        if shell:
            env["WAYLAND_DEBUG"] = "client"
        with APPS["launched"](command, env, trace) as app:
            for _ in range(300):
                need(app.poll() is None, "Writer завершился до подключения UNO")
                if "Layout Switcher · Writer готов" in trace.read_text(errors="replace"):
                    break
                time.sleep(.08)
            else:
                raise RuntimeError("Таймаут подключения UNO")
            k = keyboard_factory(app, shell, trace)
            try:
                exercise(k, target, cli)
            finally:
                if hasattr(k, "x"):
                    k.x.XCloseDisplay(k.display)
    finally:
        if cli("status") != "Остановлен":
            cli("stop")


def probe(args):
    runtime = X["ensure_desktop"](args.workspace)
    os.environ.update(GSETTINGS_BACKEND="memory", NO_AT_BRIDGE="1", PYTHONDONTWRITEBYTECODE="1")
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
    with ExitStack() as stack:
        shell = None
        if args.cinnamon:
            shell = stack.enter_context(X["cinnamon_desktop"](runtime))
        else:
            for kind in ("session", "system"):
                stack.enter_context(X["private_bus"](runtime, kind))
        run_test(args.binary, runtime, shell, APPS["Keyboard"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--cinnamon", action="store_true")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.workspace:
        return probe(args)
    with tempfile.TemporaryDirectory(prefix="layout-writer-check-") as root:
        X["isolated"](Path(root).resolve(), args.binary.resolve(strict=True),
                      args.cinnamon, script=__file__, timeout=95)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, RuntimeError, OSError, sp.SubprocessError) as error:
        sys.exit(f"Проверка прервана. {error}")
