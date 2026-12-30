"""Verify the window identity on X11 and capture both Mint-Y themes on nested Cinnamon."""
import argparse
import json
import os
from pathlib import Path
import re
import runpy
import subprocess as sp
import tempfile
import time
import uuid

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
desk = runpy.run_path(str(ROOT / "tools/check-editor.py"))
require, wait = desk["require"], desk["wait_until"]
ICONS = ROOT / "assets/icons/hicolor"


def pixels(side):
    with Image.open(ICONS / f"{side}x{side}/apps/layout-switcher.png") as icon:
        require(icon.size == (side, side) and icon.mode == "RGBA", "Неверный формат PNG")
        return icon.tobytes()


def window_icon(pid):
    from Xlib import display, Xatom
    connection = display.Display()
    try:
        def property_data(window, key):
            prop = window.get_full_property(connection.intern_atom(key), Xatom.CARDINAL)
            return list(prop.value) if prop else []

        root = connection.screen().root
        clients = root.get_full_property(connection.intern_atom("_NET_CLIENT_LIST"), Xatom.WINDOW)
        windows = [connection.create_resource_object("window", xid) for xid in clients.value]
        [window] = [w for w in windows if property_data(w, "_NET_WM_PID") == [pid]]
        identity = window.get_wm_class()
        # ICCCM WM_NAME can be COMPOUND_TEXT for Cyrillic. Check the UTF-8
        # title used by modern X11 task lists and window switchers.
        title = window.get_full_property(connection.intern_atom("_NET_WM_NAME"),
                                         connection.intern_atom("UTF8_STRING"))
        require(title and title.value.decode("utf-8") == "RЯ Switch", "Неверный _NET_WM_NAME")
        require(identity == ("layout-switcher", "layout-switcher"), f"WM_CLASS {identity}")
        values = property_data(window, "_NET_WM_ICON")
        sizes, start = [], 0
        while start < len(values):
            width, height = values[start:start + 2]
            start += 2
            require(width == height and 0 < width <= 512, "Неверные размеры значка X11")
            end = start + width * height
            data = pixels(width)
            expected = [int.from_bytes(data[i+3:i+4] + data[i:i+3], "big")
                        for i in range(0, len(data), 4)]
            require(values[start:end] == expected, f"_NET_WM_ICON отличается при {width} px")
            sizes.append(width)
            start = end
        require({16, 22, 24, 32, 48, 64}.issubset(sizes), f"Размеры X11 {sizes}")
        print("X11 · WM_CLASS", identity, "· _NET_WM_ICON", sizes)
    finally:
        connection.close()


def check_sound_layout(rgb):
    # Mint-Y uses a solid page background between rows. Scan across the
    # blank upper padding of each entry and its three buttons, above text.
    width, height = rgb.size
    pixel = rgb.load()
    background = pixel[width - 15, height // 2]

    def spans(start, stop, color_at):
        begin = None
        for i in range(start, stop + 1):
            if i == stop or color_at(i) == background:
                if begin is not None and i - begin >= 24:
                    yield begin, i
                begin = None
            elif begin is None:
                begin = i

    rows = list(spans(90, height - 45, lambda y: pixel[width * 3 // 4, y]))
    require(len(rows) == 8, "Не видны все восемь полей звуков")
    require(len({b - a for a, b in rows}) == 1 and
            len({b[0] - a[0] for a, b in zip(rows, rows[1:])}) == 1,
            "Разная высота или шаг строк звуков")
    columns = {tuple(spans(width * 2 // 5, width - 14, lambda x: pixel[x, top + 6]))
               for top, _ in rows}
    require(len(columns) == 1 and len(next(iter(columns))) == 4,
            "Поля звуков или кнопки не выровнены")
    field, *buttons = columns.pop()
    require(len({b - a for a, b in buttons}) == 1, "Разная ширина кнопок звуков")
    print("Звуки ·", len(rows), "строк · ширина поля", field[1] - field[0], "px")


def capture(folder, name):
    png = folder / f"{name}-{uuid.uuid4()}.png"
    ok = desk["bus_call"]("session", "org.cinnamon.Screenshot", "/org/cinnamon/Screenshot",
                          "ScreenshotWindow", "bbsb", "false", "false", str(png), "false")
    require(ok and png.is_file(), "Нет снимка Cinnamon")
    print(png, flush=True)
    with Image.open(png) as picture:
        rgb = picture.convert("RGB")
        # Match the opaque centre of the actual 32 px title icon.
        data = pixels(32)
        row = data[16 * 128:17 * 128]
        key = b"".join(row[i:i+3] for i in range(4, 124, 4))
        require(key in rgb.crop((0, 0, rgb.width, 72)).tobytes(), "В заголовке нет значка")
        if name.startswith("sounds-"):
            check_sound_layout(rgb)
        # Ignore the pointer, scroll bar, sidebar and transient status bar.
        return rgb.crop((rgb.width // 3, 104, rgb.width // 2, rgb.height - 65)).tobytes()


def check_tabs(shell, process, folder, suffix, cli):
    # Run only in the nested shell created below. Confirm both the outer
    # X11 window and the focused inner Wayland client before each scroll.
    wid = sp.check_output(["xdotool", "getactivewindow"], text=True).strip()
    props = sp.check_output(["xprop", "-id", wid, "_NET_WM_PID", "_NET_WM_NAME"], text=True)
    require(shell.poll() is None and f"= {shell.pid}\n" in props and "cinnamon" in props.lower(),
            "Нет фокуса вложенного Cinnamon")
    # Only the synthetic window in the private Cinnamon session is eligible.
    def focus():
        query = ("(() => {const w=global.display.focus_window; if (!w) return []; "
                 "const b=w.get_frame_rect(), [x,y]=global.get_pointer(); "
                 "return [w.get_pid(), b.x,b.y,b.width,b.height,x,y];})()")
        data = sp.check_output(["busctl", "--address=" + os.environ["DBUS_SESSION_BUS_ADDRESS"],
                                "--json=short", "call", "org.Cinnamon", "/org/Cinnamon",
                                "org.Cinnamon", "Eval", "s", query], text=True, timeout=3)
        ok, raw = json.loads(data)["data"]
        info = json.loads(raw) if ok else []
        require(info and process.poll() is None and info[0] == process.pid, "Нет фокуса настроек")
        return info[1:]

    start = capture(folder, "settings-" + suffix)
    x, y, width, height, _, _ = focus()
    sp.run(["xdotool", "key", "--repeat", "27", "--delay", "48", "Tab"], check=True, timeout=4)
    for dx in (35, 0):
        sp.run(["xdotool", "mousemove", "--window", wid, str(x + int(width * .36) + dx),
                str(y + int(height * .53)), "sleep", ".3"], check=True, timeout=3)
    *_, px, py = focus()
    require(.31 < (px-x)/width < .43 and .22 < (py-y)/height < .8, "Указатель вне подписей")
    sp.run(["xdotool", "click", "--repeat", "2", "--delay", "65", "5"], timeout=4, check=True)
    time.sleep(.65)
    end = capture(folder, "keys-" + suffix)
    require(start != end, "Вкладка настроек не прокрутилась")

    # The fifth navigation button is Sounds in both Mint-Y themes.
    # Verify the pointer stays in the sidebar, away from audio controls.
    x, y, width, height, _, _ = focus()
    sp.run(["xdotool", "mousemove", "--window", wid, str(x + 95), str(y + 240),
            "sleep", ".25"], check=True, timeout=3)
    *_, px, py = focus()
    require(abs(px - x - 95) <= 3 and abs(py - y - 240) <= 3, "Указатель вне кнопки «Звуки»")
    sp.run(["xdotool", "click", "1"], timeout=3, check=True)
    time.sleep(.45)
    focus()
    require(capture(folder, "sounds-" + suffix) != end, "Не открылась вкладка звуков")

    def click_at(dx, dy):
        x, y, *_ = focus()
        sp.run(["xdotool", "mousemove", "--window", wid, str(x + dx), str(y + dy),
                "sleep", ".22"], check=True, timeout=3)
        *_, px, py = focus()
        require(abs(px - x - dx) <= 3 and abs(py - y - dy) <= 3, "Указатель вне цели")
        sp.run(["xdotool", "click", "1"], timeout=3, check=True)
        time.sleep(.42)

    def keys(*names):
        focus()
        sp.run(["xdotool", "key", "--delay", "95", *names], check=True, timeout=4)
        time.sleep(.35)

    require(json.loads(cli("list", "words")) == {}, "Нужен пустой словарь")
    click_at(95, 155)
    keys("z", "i", "g", "Return")
    require(json.loads(cli("list", "words")) == {"zig": "EN"}, "Не сохранилось слово")
    keys("r", "u", "s", "t")
    capture(folder, "dictionary-" + suffix)
    keys("Tab", "Tab", "Down")
    click_at(730, 266)
    require(json.loads(cli("list", "words")) == {}, "Не удалилось выбранное слово")
    click_at(720, 192)
    require(json.loads(cli("list", "words")) == {"rust": "EN"}, "Не сохранился черновик")
    cli("remove", "words", "rust")


def exercise(binary, mode, theme, folder, shell=None):
    wayland = mode == "wayland"
    env = dict(os.environ, GDK_BACKEND=mode, XDG_SESSION_TYPE=mode, GTK_THEME=theme,
               NO_AT_BRIDGE="1", GIO_USE_VFS="local", GTK_IM_MODULE="simple")
    if wayland:
        del env["DISPLAY"]
        env["WAYLAND_DISPLAY"] = "wayland-0"
        for schema, key in [("org.cinnamon.desktop.interface", "gtk-theme"),
                            ("org.cinnamon.theme", "name")]:
            sp.run(["gsettings", "set", schema, key, theme], check=True)
        env["WAYLAND_DEBUG"] = "client"

    def cli(*args):
        return sp.check_output([binary, *args], env=env, text=True, timeout=6).strip()

    require(cli("status") == "Остановлен", "Нужен изолированный профиль")
    with tempfile.TemporaryFile() as log, desk["process"](
            [binary, "--serve"], env=env, stdout=sp.DEVNULL, stderr=log) as process:
        active = lambda: f"PID {process.pid}" in cli("status")
        try:
            wait(active, "Запуск")
            require(Path(f"/proc/{process.pid}/exe").samefile(binary), "Чужой процесс")
            require(Path(f"/proc/{process.pid}/comm").read_text().rstrip("\n") == "RЯ Switch",
                    "Неверное имя процесса в системном мониторе")
            cli("show")
            time.sleep(.8)
            if wayland:
                suffix = "dark" if theme.endswith("Dark") else "light"
                capture(folder, "overview-" + suffix)
                cli("settings")
                time.sleep(.5)
                config = cli("config")
                check_tabs(shell, process, folder, suffix, cli)
                require(config == cli("config"), "Проверка вкладок изменила настройки")
            else:
                window_icon(process.pid)
        finally:
            if process.poll() is None and active():
                cli("stop")
                process.wait(timeout=6)
            log.seek(0)
            output = log.read()
            if process.returncode:
                print(output[-800:].decode(errors="replace"))
        require(process.returncode == 0, "Ошибка процесса")
        require(not re.search(rb"Theme parsing error|Gtk-CRITICAL|GLib-GObject-(WARNING|CRITICAL)", output),
                "Ошибка GTK или правил CSS")
        if wayland:
            require(re.search(rb'set_app_id\("layout-switcher"\)', output), "Неверный app_id")
            print("Cinnamon Wayland ·", theme, "· app_id layout-switcher")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    folder = args.out.resolve()
    if args.workspace:
        runtime = desk["ensure_desktop"](args.workspace)
        with desk["private_bus"](runtime, "session"), desk["private_bus"](runtime, "system"):
            exercise(binary, "x11", "Mint-Y", folder)
        with desk["cinnamon_desktop"](runtime) as shell:
            for theme in ("Mint-Y", "Mint-Y-Dark"):
                exercise(binary, "wayland", theme, folder, shell)
    else:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="layout-brand-") as tmp:
            desk["isolated"](Path(tmp), binary, False, script=__file__,
                             extra=["--out", str(folder)], timeout=65)


if __name__ == "__main__":
    main()
