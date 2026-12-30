"""X11/Xvfb + Metacity + Xed, плавающий индикатор при 100 и 125 % текста.

python3 -B tools/check-indicator.py "$PWD/target/release/layout-switcher"
Нужны зависимости check-editor.py, agent-workspace-linux и python3-xlib.
"""
import argparse
from contextlib import closing
import os
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
from time import monotonic, sleep

from Xlib import X, display
from Xlib.ext import xtest

apps = runpy.run_path(str(Path(__file__).with_name("check-apps.py")))
qa = apps["X"]
need = qa["require"]
wait = qa["wait_until"]
TITLE = "Layout Switcher · Индикатор"


def exercise(d, k, service, target, cli):
    root = d.screen().root

    def ids(w, name):
        prop = w.get_full_property(d.intern_atom(name), X.AnyPropertyType)
        return list(prop.value) if prop else []

    def indicator():
        for wid in ids(root, "_NET_CLIENT_LIST"):
            w = d.create_resource_object("window", wid)
            if (ids(w, "_NET_WM_PID") == [service.pid]
                    and w.get_full_text_property(d.intern_atom("_NET_WM_NAME")) == TITLE):
                return w

    def geometry(window):
        p = root.translate_coords(window, 0, 0)
        g = window.get_geometry()
        return p.x, p.y, g.width, g.height

    wait(lambda: k.focused() and indicator(), "Xed и окно индикатора")
    sleep(.5)
    need(k.focused(), "Xed не получил фокус")
    editor = d.create_resource_object("window", ids(root, "_NET_ACTIVE_WINDOW")[0])
    panel = indicator()
    need(panel and ids(editor, "_NET_WM_PID") == [k.process.pid], "Неверные процессы окон")
    need(k.group() == 0, "Ожидалась начальная группа EN")
    # GTK can focus a private child of the WM toplevel. Verify ownership once,
    # then require the exact same X focus window for every input and sample.
    initial = d.get_input_focus().focus
    ancestor = initial
    while ancestor not in (root, editor):
        need(hasattr(ancestor, "query_tree"), "Отсутствует окно фокуса X11")
        ancestor = ancestor.query_tree().parent
    need(ancestor == editor, "Окно фокуса не принадлежит Xed")
    initial.change_attributes(event_mask=X.FocusChangeMask)
    panel.change_attributes(event_mask=X.FocusChangeMask | X.StructureNotifyMask)
    d.sync()
    maps = []

    def check():
        # Check keyboard focus on every input and observe even short transfers
        # between polls. Ignore the synthetic focus notifications of pointer grabs.
        need(service.poll() is None and k.process.poll() is None, "Процесс окна завершился")
        focus = d.get_input_focus().focus
        owner = ids(root, "_NET_ACTIVE_WINDOW")
        need(focus == initial and owner == [editor.id],
             f"Фокус покинул Xed {editor!r} — фокус {focus!r}, active {owner}, panel {panel!r}")
        while d.pending_events():
            e = d.next_event()
            if e.type in (X.FocusIn, X.FocusOut) and e.mode not in (X.NotifyGrab, X.NotifyUngrab):
                need(not (e.window == panel and e.type == X.FocusIn
                          or e.window == initial and e.type == X.FocusOut),
                     "X11 зарегистрировал перехват фокуса")
            if e.type in (X.MapNotify, X.UnmapNotify) and e.window == panel:
                maps.append(e.type)

    def shown():
        check()
        return panel.get_attributes().map_state == X.IsViewable

    def hold(seconds, visible=True):
        until = monotonic() + seconds
        while True:
            need(shown() == visible, "Видимость индикатора изменилась вне ожидаемого интервала")
            if monotonic() >= until:
                break
            sleep(.015)

    def pointer(kind, detail=0, **coords):
        check()
        xtest.fake_input(d, kind, detail, **coords)
        d.sync()

    def gesture(button, dest=None):
        need(shown(), "Индикатор скрыт до щелчка")
        x, y, w, h = geometry(panel)
        cx, cy = x + w // 2, y + h // 2
        pointer(X.MotionNotify, root=root, x=cx, y=cy)
        sleep(.05)
        p = panel.query_pointer()
        need(0 <= p.win_x < w and 0 <= p.win_y < h, "Указатель вне индикатора")
        pointer(X.ButtonPress, button)
        if dest:
            sleep(.12)
            for i in range(1, 11):
                pointer(X.MotionNotify, root=root, x=cx + (dest[0] - cx) * i // 10,
                        y=cy + (dest[1] - cy) * i // 10)
                sleep(.025)
        pointer(X.ButtonRelease, button)
        pointer(X.MotionNotify, root=root, x=5, y=5)

    def click(group):
        need(k.group() != group, "Неверная группа до щелчка")
        gesture(1)
        deadline = monotonic() + 1
        while k.group() != group:
            need(monotonic() < deadline and shown(), "Щелчок не изменил XKB")
            sleep(.005)
        return monotonic()

    def letter():
        check()
        xtest.fake_input(d, X.KeyPress, 39)  # physical S
        d.sync()
        start = monotonic()
        xtest.fake_input(d, X.KeyRelease, 39)
        d.sync()
        return start

    def hidden_after(start):
        # Wall time to the first non-viewable sample, polled every 15 ms.
        while shown():
            need(monotonic() - start < 3, "Индикатор не скрылся")
            sleep(.015)
        elapsed = monotonic() - start
        # Two seconds plus polling of the desktop state (250 ms) and GTK scheduling.
        need(1.95 <= elapsed <= 2.85, f"Неверное время автоскрытия — {elapsed:.3f} с")
        return elapsed

    # Place the indicator over the actual editor, then verify pinning by
    # attempting the same right-button movement to another point.
    ex, ey, ew, eh = geometry(editor)
    original = geometry(panel)
    dest = (ex + ew // 2, ey + eh // 2)
    gesture(3, dest)
    hold(.3)
    position = geometry(panel)
    x, y, w, h = position
    need(original[:2] != position[:2] and ex <= x <= ex + ew - w and ey <= y <= ey + eh - h,
         f"Индикатор не переместился над Xed — {original}, {position}")
    Path("size").write_text(f"{w} {h}")
    cli("set", "pinned", "true")
    hold(.6)
    gesture(3, (ex + ew // 4, ey + eh // 4))
    hold(.3)
    need(geometry(panel) == position, "Закреплённый индикатор переместился")
    print("Xed", geometry(editor), "индикатор", original, "→", position, "закреплён", flush=True)

    cli("set", "indicator", "flags")
    hold(.55)
    flags = geometry(panel)[2:]
    need(cli("get", "indicator") == "flags", "Не выбран режим флагов")
    print("Флаги", flags, flush=True)
    click(1)
    letter()
    hold(.4)
    click(0)
    letter()
    hold(2.7)
    need(not maps, "Мигание при отключённом автоскрытии")

    cli("set", "indicator", "letters")
    cli("set", "autohide", "true")
    hold(1)  # Distinguish the timeout on toggle from the one restarted on click.
    need(geometry(panel)[2:] == (w, h) and cli("get", "indicator") == "letters",
         "Индикатор не вернулся к исходному размеру и режиму")
    changed = click(1)
    idle = hidden_after(changed)
    letter()
    hold(.5, False)
    need(maps == [X.UnmapNotify], "Клавиша вновь показала скрытый индикатор")

    # An external XKB switch must map the previously hidden window again.
    check()
    k.prepare(0)
    wait(shown, "повторное появление при смене XKB")
    first = letter()
    for _ in range(4):
        hold(.7)
        last = letter()
    active = last - first
    after = hidden_after(last)
    hold(.25, False)
    need(maps == [X.UnmapNotify, X.MapNotify, X.UnmapNotify], "Мигание при продолжении ввода")
    k.type([39], [37])  # Ctrl+S
    expected = "ыsыsssss"
    wait(lambda: target.read_text().removesuffix("\n") == expected, "сохранённый текст Xed")
    check()
    print(f"После смены {idle:.3f} с, набор {active:.3f} с, после последней клавиши {after:.3f} с,"
          f" Xed {expected!r}, фокус сохранён", flush=True)


def probe(args):
    runtime = qa["ensure_desktop"](args.workspace)
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
    with qa["private_bus"](runtime, "session"), qa["private_bus"](runtime, "system"):
        env = dict(os.environ, XDG_SESSION_TYPE="x11", GDK_BACKEND="x11", GDK_DPI_SCALE=args.scale,
                   PULSE_SERVER=f"unix:{runtime}/none", PIPEWIRE_REMOTE="missing", NO_AT_BRIDGE="1")

        def cli(*cmd):
            return sp.check_output([args.binary, *cmd], env=env, text=True, timeout=5).strip()

        print(cli("--version"), "X11, GDK_DPI_SCALE=" + args.scale, flush=True)
        need(cli("status") == "Остановлен", "Профиль занят")
        cli("set", "notifications", "false")
        cli("set", "floating", "true")
        target = Path.cwd() / "layout-test-indicator.txt"
        target.touch(exist_ok=False)
        command = [args.binary, "run", "--", "xed", "--standalone", target]
        with qa["process"]([args.binary, "--serve"], env=env) as service:
            wait(lambda: f"PID {service.pid}" in cli("status"), "запуск службы")
            trace = Path("xed.log")
            with apps["launched"](command, env, trace) as xed, closing(display.Display()) as d:
                k = apps["Keyboard"](xed, None, trace)
                try:
                    wait(k.focused, "окно Xed")
                    module = args.binary.with_name("liblayout_switcher.so")
                    need(str(module) in Path(f"/proc/{xed.pid}/maps").read_text(), "Модуль GTK не загружен")
                    exercise(d, k, service, target, cli)
                finally:
                    k.x.XCloseDisplay(k.display)
            cli("stop")
            need(service.wait(timeout=4) == 0, "Служба не остановилась")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--scale", choices=("1", "1.25"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    need(args.binary.is_absolute() and args.binary.is_file() and os.access(args.binary, os.X_OK),
         "Укажите абсолютный путь к программе")
    args.binary = args.binary.resolve()
    if args.workspace:
        return probe(args)
    sizes = []
    for scale in ("1", "1.25"):
        with tempfile.TemporaryDirectory(prefix="layout-indicator-") as tmp:
            root = Path(tmp).resolve()
            qa["isolated"](root, args.binary, False, script=__file__, extra=["--scale", scale], timeout=55)
            sizes.append(tuple(map(int, (root / "size").read_text().split())))
    need(sizes[1][0] > sizes[0][0] and sizes[1][1] > sizes[0][1],
         f"Не подтверждён рост размеров индикатора — {sizes}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError, KeyError, ValueError) as error:
        sys.exit(f"Проверка прервана. {error}")
