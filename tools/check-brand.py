"""Verify the window identity on X11 and capture both Mint-Y themes on nested Cinnamon."""
import argparse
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


def exercise(binary, mode, theme, folder):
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
            cli("show")
            time.sleep(.8)
            if wayland:
                suffix = "dark" if theme.endswith("Dark") else "light"
                capture(folder, "overview-" + suffix)
                cli("settings")
                time.sleep(.5)
                capture(folder, "settings-" + suffix)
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
        with desk["cinnamon_desktop"](runtime):
            for theme in ("Mint-Y", "Mint-Y-Dark"):
                exercise(binary, "wayland", theme, folder)
    else:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="layout-brand-") as tmp:
            desk["isolated"](Path(tmp), binary, False, script=__file__,
                             extra=["--out", str(folder)], timeout=65)


if __name__ == "__main__":
    main()
