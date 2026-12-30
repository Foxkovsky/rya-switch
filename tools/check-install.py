"""Проверить доверенный .tar.gz и соседнюю .sha256 в одноразовом профиле.

С --gui или --cinnamon используется отдельный скрытый рабочий стол agent-workspace-linux.
Клавиатура и мышь не используются.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess as sp
import sys
import tarfile
import tempfile
import time
import uuid


NAME = "layout-switcher"
BRAND = "RЯ Switch"
LEGACY_BRAND = "Layout Switcher"
DESKTOP = NAME + ".desktop"
INSTALLER = runpy.run_path(str(Path(__file__).resolve().parents[1] / "packaging/install.py"))
ICONS = INSTALLER["ICONS"]


def check(ok, message):
    if not ok:
        raise ValueError(message)


def identity(bundle):
    version = json.loads((bundle / "build.json").read_bytes())["version"]
    brand = LEGACY_BRAND if tuple(map(int, version.split("."))) < (0, 6, 2) else BRAND
    return brand, version


def verified_digest(archive):
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    check(Path(str(archive) + ".sha256").read_text().strip() == digest + "  " + archive.name,
          "Не совпадает SHA-256 или имя архива")
    return digest


def unpack(archive, directory):
    digest = verified_digest(archive)
    stem = archive.name.removesuffix(".tar.gz")
    check(re.fullmatch(r"layout-switcher-\d+\.\d+\.\d+-[a-f0-9]{12}-linux-x86_64", stem),
          "Неверное имя пакета")
    with tarfile.open(archive, "r:gz") as tar:
        entries = {m.name for m in tar}
        check(len(tar.getmembers()) == len(entries)
              and entries in [{stem + "/" + name for name in (*files, "build.json")}
                              for files in INSTALLER["FORMATS"].values()]
              and all(m.isfile() and m.size <= 64 * 1024 * 1024 for m in tar),
              "Неожиданный состав пакета")
        tar.extractall(directory, filter="data")
    bundle = directory / stem
    info = INSTALLER["verify"](bundle)
    check(stem == f"{NAME}-{info['version']}-{info['commit'][:12]}-linux-x86_64",
          "Версия или коммит не совпадают с именем файла")
    print(f"{info['version']}  {info['commit']}  SHA-256 {digest}")
    return bundle


def check_deb(deb, bundle, directory):
    digest = verified_digest(deb)
    if identity(bundle)[0] == BRAND:
        fields = sp.check_output(["dpkg-deb", "--field", deb, "Package", "Homepage", "Description"],
                                 encoding="utf-8", timeout=10).splitlines()
        check(f"Package: {NAME}" in fields and "Homepage: https://github.com/Foxkovsky/rya-switch" in fields
              and any(line.startswith(f"Description: {BRAND} ") for line in fields),
              "Неверные имя пакета, описание или страница проекта")
    sp.run(["dpkg-deb", "--extract", deb, directory], check=True, timeout=30)
    share = directory / "usr/share"
    icons = ICONS if (bundle / "icons").is_dir() else ()
    for path, source in [(share / "applications" / DESKTOP, bundle / DESKTOP),
                         (share / "doc" / NAME / "build.json", bundle / "build.json"),
                         *((share / name, bundle / name) for name in icons)]:
        check(path.resolve() == path and path.is_file() and path.read_bytes() == source.read_bytes(),
              f"Содержимое DEB отличается от архива — {path}")
    print(f"DEB — запись меню и {len(icons)} значков hicolor, SHA-256 {digest}")


def exercise(env, current, previous, gui):
    home = Path(env["HOME"])
    data = Path(env["XDG_DATA_HOME"])
    config = Path(env["XDG_CONFIG_HOME"])
    profile = config / NAME
    login = config / "autostart" / DESKTOP
    cli = home / ".local/bin" / NAME
    lib = home / ".local/lib" / NAME
    menu = data / "applications" / DESKTOP
    icons = [data / name for name in ICONS] if (current / "icons").is_dir() else []
    registration = home / ".mozilla/native-messaging-hosts/org.layout_switcher.firefox.json"

    def run(*cmd, expect=True, text=""):
        result = sp.run(cmd, env=env, cwd=home, timeout=12, text=True, input=text, capture_output=True)
        check((result.returncode == 0) == expect, f"Ошибка команды {cmd}. {result.stderr}")
        return result.stdout.strip()

    def setup(action, bundle=current, **kwargs):
        run(sys.executable, "-B", bundle / "install.py", action, **kwargs)

    def check_icons(bundle):
        if not (bundle / "icons").exists():
            check(not any(os.path.lexists(p) for p in icons), "Значки у старого пакета")
            return
        check(f"Icon={NAME}" in menu.read_text().splitlines(), "Не задан значок в меню")
        for name in ICONS:
            path = data / name
            check(path.is_symlink() and not path.readlink().is_absolute()
                  and path.resolve() == lib / name and path.read_bytes() == (bundle / name).read_bytes(),
                  f"Не зарегистрирован значок — {path}")
        if gui:
            found = run("/usr/bin/python3", "-B", "-c",
                        "import gi; gi.require_version('Gtk','3.0'); from gi.repository import Gtk; "
                        "print(Gtk.IconTheme.get_default().lookup_icon('layout-switcher',48,0).get_filename())")
            check(Path(found).resolve() in [lib / name for name in ICONS],
                  f"GTK выбрал другой значок — {found}")

    def check_identity(bundle):
        brand, version = identity(bundle)
        check(run(cli, "--version") == f"{brand} {version}", "Имя или версия не соответствуют пакету")
        entry = menu.read_text().split("[Desktop Action", 1)[0].splitlines()
        check(f"Name={brand}" in entry and (brand != BRAND or f"Name[ru]={brand}" in entry),
              "Неверное имя программы в меню")

    def first_start(bundle):
        check(cli.resolve() == lib / NAME and (lib / "liblayout_switcher.so").is_file(),
              "Нет команды или соседнего модуля")
        check(menu.is_file() and str(lib / NAME) in menu.read_text(), "Неверный пункт меню")
        check_identity(bundle)
        run("desktop-file-validate", menu)
        check(run(cli, "status") == "Остановлен", "Самопроизвольный запуск")
        for key in ("autostart", "diary", "history", "history-persist"):
            check(run(cli, "get", key) == "false", f"Самопроизвольное включение {key}")
        check(not login.exists(), "Создан автозапуск")
        check(run(cli, "convert", "EN", text="ghbdtn") == "привет", "Не работает CLI")

    def launch(bundle):
        # Use the installed desktop file by ID, without adding ~/.local/bin to PATH.
        run("gtk-launch", NAME)
        for _ in range(60):
            time.sleep(0.08)
            status = run(cli, "status")
            if "окно открыто" in status:
                pid = re.search(r"\bPID (\d+)", status)[1]
                check(Path(f"/proc/{pid}/exe").samefile(lib / NAME), "Запущена другая копия")
                if env["GDK_BACKEND"] == "wayland":
                    vars_ = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
                    check(b"GDK_BACKEND=wayland" in vars_ and b"WAYLAND_DISPLAY=wayland-0" in vars_
                          and not any(item.startswith(b"DISPLAY=") for item in vars_),
                          "Не подтверждено подключение без X11")
                else:
                    windows = run("xdotool", "search", "--onlyvisible", "--all", "--pid", pid,
                                  "--name", "^" + identity(bundle)[0] + "$")
                    check(len(windows.splitlines()) == 1, "Нужно ровно одно окно")
                check(f"PID {pid}" in run(cli, "show"), "Повторный вызов открыл другой экземпляр")
                print("Меню XDG —", status)
                return
        raise ValueError("Пункт меню не открыл окно")

    if not gui:
        for collision in (cli, menu, *icons[-1:]):
            collision.parent.mkdir(parents=True, exist_ok=True)
            collision.write_text("foreign")
            setup("install", expect=False)
            check(collision.read_text() == "foreign" and not lib.exists(), "Затёрт чужой файл")
            collision.unlink()
    setup("install", previous)
    first_start(previous)
    check_icons(previous)
    if gui:
        launch(previous)
    old_host = None
    if (previous / "integrations/firefox").is_dir() and identity(previous)[0] == LEGACY_BRAND:
        (home / ".mozilla").mkdir(exist_ok=True)
        run(cli, "firefox", "prepare")
        old_host = registration.read_bytes()
        check(json.loads(old_host)["description"] == LEGACY_BRAND, "Нет прежней регистрации Firefox")
    run(cli, "put", "rules", "example", "keep")
    run(cli, "set", "autostart", "true")
    before = (profile / "config.json").read_bytes()
    check(login.is_file(), "Нет записи автозапуска")
    setup("install")
    check_icons(current)
    if icons and not gui:
        # A foreign link replaces one icon. Both removal and update must stop before any changes.
        foreign = icons[-1].with_name("other.svg")
        foreign.write_text("foreign")
        icons[-1].unlink()
        icons[-1].symlink_to(foreign)
        for action in ("install", "uninstall", "purge"):
            setup(action, expect=False)
            check(icons[-1].readlink() == foreign and foreign.read_text() == "foreign"
                  and cli.is_file() and menu.is_file() and icons[0].is_file(), "Затёрт чужой значок")
        icons[-1].unlink()
        setup("install")
        check_icons(current)
        print(f"Регистрация и восстановление {len(icons)} значков hicolor, защита чужих файлов — успешно")
    check_identity(current)
    run("desktop-file-validate", menu)
    if "[Desktop Action Share]" in (current / DESKTOP).read_text():
        check("Actions=Share;" in menu.read_text() and "[Desktop Action Share]" in menu.read_text()
              and menu.read_text().splitlines().count(
                  next(line for line in menu.read_text().splitlines() if line.startswith("Exec="))
                  .removesuffix(" show") + " share") == 1, "Не подключено действие Share")
        check(run(cli, "get", "diary-on-copy") == "false", "Запись при копировании включилась сама")
    check((profile / "config.json").read_bytes() == before and login.is_file(),
          "Обновление изменило профиль")
    check(run(cli, "status") == "Остановлен", "Старый процесс остался после обновления")
    print("Установка, настройки и замена предыдущей копии — успешно")
    if gui:
        launch(current)
    if (lib / "integrations").exists():
        extra = lib / "integrations/code/foreign"
        extra.write_text("keep")
        setup("install", expect=False)
        check(extra.read_text() == "keep", "Обновление затёрло посторонний файл")
        extra.unlink()
        (home / ".mozilla").mkdir(exist_ok=True)
        if old_host is not None:
            run(cli, "firefox", "prepare")
            run(cli, "firefox", "remove")
            check(not registration.exists(), "Старая регистрация Firefox не распознана")
        run(cli, "firefox", "prepare")
        run(cli, "firefox", "prepare")
        host = json.loads(registration.read_text())
        check(host["path"] == str(lib / NAME) and host["description"] == identity(current)[0],
              "Неверные путь или имя Firefox")
        run(cli, "firefox", "remove")
        check(not registration.exists(), "Подключение осталось")
        registration.write_text("foreign")
        for action in ("prepare", "remove"):
            run(cli, "firefox", action, expect=False)
            check(registration.read_text() == "foreign", "Затёрта чужая регистрация")
        registration.unlink()
        run(cli, "firefox", "prepare")
        extensions = data / NAME / "code-extensions"
        extensions.mkdir(parents=True, exist_ok=True)
        (extensions / "code").symlink_to(lib / "integrations/code")
        (extensions / "other").write_text("keep")
    extra = lib / "foreign"
    extra.write_text("keep")
    setup("uninstall", expect=False)
    check(extra.read_text() == "keep" and cli.is_file(), "Затёрт посторонний файл")
    extra.unlink()
    if not gui:
        run(cli, "diary", "enable")
        run(cli, "diary", "add", text="вымышленная запись")
        run(cli, "history", "enable")
        run(cli, "set", "history-persist", "true")
        run(cli, "history", "add", text="тестовая копия")
    managed = (lib / "integrations").exists()
    setup("uninstall")
    if managed:
        check(not registration.exists() and not (extensions / "code").is_symlink()
              and (extensions / "other").read_text() == "keep", "Ошибка отключения клиентов")
    check(not any(os.path.lexists(p) for p in (cli, lib, menu, login, *icons)), "Файлы программы остались")
    check(run(current / NAME, "status") == "Остановлен", "Процесс остался после удаления")
    check(json.loads(run(current / NAME, "list", "rules")) == {"example": "keep"},
          "Обычное удаление повредило профиль")
    if not gui:
        for name in ("diary", "history"):
            check(json.loads(run(current / NAME, name, "status"))["entries"] == 1,
                  "Обычное удаление повредило записи")
    setup("purge")
    check(not profile.exists(), "После очистки остались данные")
    setup("install")
    first_start(current)
    check_icons(current)
    if gui:
        launch(current)
    if old_host is not None:
        # Also test direct removal of a registration left by the old binary.
        registration.parent.mkdir(parents=True, exist_ok=True)
        registration.write_bytes(old_host)
    setup("purge")
    check(not registration.exists(), "Осталась старая регистрация Firefox")
    check(not any(os.path.lexists(p) for p in (cli, lib, menu, login, profile, *icons)),
          "Остатки после повторной установки")
    if icons and not gui:
        check(foreign.read_text() == "foreign", "Удалён соседний значок")
    print("Удаление, очистка и повторная чистая установка — успешно")


def isolated(root, bundle, previous, cinnamon):
    # The existing Xed harness already handles the AWL lifecycle and teardown.
    harness = runpy.run_path(str(Path(__file__).with_name("check-editor.py")))
    root.mkdir(mode=0o700)
    harness["isolated"](root, bundle, cinnamon, script=__file__, extra=("--previous", str(previous)))


def desktop(workspace, bundle, previous, cinnamon):
    tools = runpy.run_path(str(Path(__file__).with_name("check-editor.py")))
    runtime = tools["ensure_desktop"](workspace)
    if cinnamon:
        with tools["cinnamon_desktop"](runtime):
            env = dict(os.environ, GDK_BACKEND="wayland", WAYLAND_DISPLAY="wayland-0",
                       XDG_SESSION_TYPE="wayland", NO_AT_BRIDGE="1", PATH="/usr/bin:/bin",
                       XDG_CONFIG_DIRS=str(Path.cwd()), XDG_DATA_DIRS="/usr/share")
            del env["DISPLAY"]
            return exercise(env, bundle, previous, True)
    with tools["private_bus"](runtime, "session"), tools["private_bus"](runtime, "system"):
        env = dict(os.environ, GDK_BACKEND="x11", NO_AT_BRIDGE="1", PATH="/usr/bin:/bin",
                   XDG_CONFIG_DIRS=str(Path.cwd()), XDG_DATA_DIRS="/usr/share")
        exercise(env, bundle, previous, True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--previous", type=Path, help="Старая версия для обновления")
    parser.add_argument("--deb", type=Path, help="Сверить меню и значки DEB с архивом без установки")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--cinnamon", action="store_true", help="Проверить меню на Cinnamon Wayland")
    group.add_argument("--gui", action="store_true", help="Дополнительно проверить меню на X11")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.workspace:
        return desktop(args.workspace, args.archive, args.previous, args.cinnamon)
    with tempfile.TemporaryDirectory(prefix="layout-check-") as tmp:
        root = Path(tmp).resolve()
        env = dict(PATH="/usr/bin:/bin", LANG="C.UTF-8")
        for key in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CONFIG_DIRS", "XDG_RUNTIME_DIR",
                    "XDG_CACHE_HOME", "XDG_STATE_HOME", "TMPDIR"):
            folder = root / ("Проба с пробелами" if key == "HOME" else key)
            folder.mkdir(mode=0o700)
            env[key] = str(folder)
        bundle = unpack(args.archive.resolve(), root / "new")
        if args.deb:
            check_deb(args.deb.resolve(), bundle, root / "deb")
        previous = unpack(args.previous.resolve(), root / "old") if args.previous else bundle
        exercise(env, bundle, previous, False)
        # Exercise 0.6.5's quoted Exec upgrade and Superlight's basename lookup
        # with a simple path as well as the spaced home above.
        with tempfile.TemporaryDirectory(prefix="layout-home-") as plain:
            simple = dict(env, HOME=plain, XDG_DATA_HOME=plain + "/.local/share")
            menu = Path(simple["XDG_DATA_HOME"]) / "applications" / DESKTOP
            for source in (previous, bundle):
                sp.run([sys.executable, "-B", source / "install.py", "install"],
                       env=simple, check=True, capture_output=True, timeout=15)
            executable = sp.check_output([
                "/usr/bin/python3", "-BI", "-c",
                "from gi.repository import Gio; import sys; "
                "print(Gio.DesktopAppInfo.new_from_filename(sys.argv[1]).get_executable())",
                menu], env=simple, text=True, timeout=8).strip()
            if re.fullmatch(r"[\w./+-]+", plain):
                check(Path(executable) == Path(plain) / ".local/lib" / NAME / NAME,
                      "Системный монитор не найдёт приложение по Exec")
            sp.run([sys.executable, "-B", bundle / "install.py", "uninstall"],
                   env=simple, check=True, capture_output=True, timeout=15)
            check(not menu.exists(), "Остался ярлык после удаления")
        if args.gui or args.cinnamon:
            isolated(root / "desktop", bundle, previous, args.cinnamon)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError, sp.SubprocessError, tarfile.TarError) as error:
        sys.exit(f"Проверка прервана. {error}")
