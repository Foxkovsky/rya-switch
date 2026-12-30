"""Установка RЯ Switch для текущего пользователя без sudo."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile
import time


NAME = "layout-switcher"
BRAND = "RЯ Switch"
LEGACY_BRAND = "Layout Switcher"
DESKTOP = NAME + ".desktop"
MANIFEST = "build.json"
BASE = (NAME, "liblayout_switcher.so", DESKTOP, "install.py", "install.md")
ASSETS = ("integrations/code/package.json", "integrations/code/extension.js",
          "integrations/terminal.bash", "integrations/writer.py", "integrations/firefox/manifest.json",
          "integrations/firefox/background.js", "integrations/firefox/field.js")
ICONS = tuple(f"icons/hicolor/{size}x{size}/apps/{NAME}.png"
              for size in (16, 22, 24, 32, 48, 64, 128, 256, 512)) + (
                  f"icons/hicolor/scalable/apps/{NAME}.svg",)
FORMATS = {1: BASE, 2: BASE + ASSETS, 3: BASE + ASSETS + ICONS}
PACKAGE = Path(__file__).resolve().parent


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def regular(path):
    require(not path.is_symlink() and path.is_file() and path.stat().st_nlink == 1,
            f"Ожидался обычный файл без ссылок — {path}")


def verify(folder):
    regular(folder / MANIFEST)
    info = json.loads((folder / MANIFEST).read_bytes())
    require(info["package"] == NAME and info["format"] in FORMATS
            and info["target"] == "x86_64-unknown-linux-gnu"
            and re.fullmatch("[a-f0-9]{40,64}", info["commit"]),
            "Неизвестный формат пакета")
    files = FORMATS[info["format"]]
    require(set(info["sha256"]) == set(files), "Неверный перечень файлов")
    expected = {Path(item) for item in (*files, MANIFEST)}
    expected.update(parent for name in files for parent in Path(name).parents if parent != Path("."))
    require(folder.is_dir() and not folder.is_symlink()
            and {p.relative_to(folder) for p in folder.rglob("*")} == expected
            and all(not (folder / item).is_symlink() for item in expected),
            f"Посторонние файлы, ссылки или неполный комплект — {folder}")
    for name in files:
        path = folder / name
        regular(path)
        with path.open("rb") as stream:
            require(hashlib.file_digest(stream, "sha256").hexdigest() == info["sha256"][name],
                    f"Файл изменён — {path}")
    if info["format"] >= 3:
        require(f"Icon={NAME}" in (folder / DESKTOP).read_text().splitlines(),
                "Неверное имя значка в меню")
    return info


def desktop(folder, binary, *, force_quote=False):
    # Exec is parsed twice by desktop implementations. No shell is involved.
    raw = str(binary)
    require(":" not in raw and not any(ord(c) < 32 or ord(c) == 127 for c in raw),
            "В пути установки недопустимы управляющие символы и двоеточие")
    escaped = "".join(("\\" if c in '\\"$`' else "") + c for c in raw)
    quoted = escaped.replace("\\", "\\\\").replace("%", "%%")
    template = (folder / DESKTOP).read_text()
    require(template.count("Exec=layout-switcher show\n") == 1, "Неверный шаблон меню")
    # Gio.get_executable() retains quotes. Superlight uses the basename as
    # a lookup key, so quote only paths that need it. Autostart always quotes.
    if not force_quote and re.fullmatch(r"[\w./+-]+", raw):
        return template.replace("Exec=layout-switcher ", f"Exec={raw} ")
    return template.replace("Exec=layout-switcher ", f'Exec="{quoted}" ')


def cli(binary, *args):
    task = sp.run([binary, *args], capture_output=True, stdin=sp.DEVNULL, text=True, timeout=6)
    require(task.returncode == 0, task.stderr.strip() or "Нет ответа от программы")
    return task.stdout.strip()


def stop(binary):
    status = cli(binary, "status")
    if status == "Остановлен":
        return
    pid = re.search(r"\bPID (\d+)\b", status)
    require(pid, "Неизвестный формат статуса. Завершите программу вручную.")
    executable = Path("/proc") / pid[1] / "exe"
    require(executable.samefile(binary), "С этим профилем работает другая копия программы.")
    cli(binary, "stop")
    for _ in range(60):
        if not executable.exists() and cli(binary, "status") == "Остановлен":
            return
        time.sleep(0.05)
    raise ValueError("Программа ещё работает. Повторите после её остановки.")


def purge(profile):
    if not profile.exists():
        return
    records = profile / "records"
    require(records.resolve() == records, "Каталог записей содержит ссылку")
    owned = [profile / "config.json", profile / "config.lock", records / "diary.guard"]
    owned += [records / f"{kind}.{suffix}" for kind in ("diary", "history")
              for suffix in ("key", "bin")]
    existing = [p for p in owned if os.path.lexists(p)]
    for path in existing:
        regular(path)
    for path in existing:
        path.unlink()
    for directory in (records, profile):
        if directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()
    if profile.exists():
        print(f"Оставлены посторонние файлы в {profile}")


def icon_links(lib, data, owned):
    # Keep one verified copy in lib. A matching filename alone never proves ownership.
    links = {}
    for name in ICONS:
        path = data / name
        require(path.parent.resolve() == path.parent, f"Ссылка в пути значка — {path}")
        target = Path(os.path.relpath(lib / name, path.parent))
        if os.path.lexists(path):
            require(owned and path.is_symlink() and path.readlink() == target,
                    f"Существующий значок не принадлежит установщику — {path}")
        links[path] = target
    return links


def remove_link(path, target):
    # The user or another installer may have changed a link while we waited for stop().
    require(path.parent.resolve() == path.parent, f"Ссылка в пути — {path}")
    if os.path.lexists(path):
        require(path.is_symlink() and path.readlink() == target,
                f"Изменилась ссылка — {path}")
        path.unlink()


def install(lib, link, menu, files, icons):
    # Stage on the same filesystem as each destination. Undo partial publication.
    text = desktop(PACKAGE, lib / NAME)
    link.parent.mkdir(parents=True, exist_ok=True)
    menu.parent.mkdir(parents=True, exist_ok=True)
    for path in icons:
        path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=lib.parent) as tmp_lib, \
            tempfile.TemporaryDirectory(dir=menu.parent) as tmp_menu:
        staging = Path(tmp_lib) / "new"
        previous = Path(tmp_lib) / "previous"
        staging.mkdir()
        for name in (*files, MANIFEST):
            (staging / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(PACKAGE / name, staging / name)
        (staging / NAME).chmod(0o755)
        verify(staging)
        staged_menu = Path(tmp_menu) / DESKTOP
        staged_menu.write_text(text)
        created = []
        if lib.exists():
            stop(lib / NAME)
            lib.rename(previous)
        installed = False
        try:
            staging.rename(lib)
            installed = True
            for path, target in {link: lib / NAME, **icons}.items():
                if not path.is_symlink():
                    path.symlink_to(target)
                    created.append((path, target))
                elif path.readlink() != target:
                    raise OSError(f"Изменилась ссылка — {path}")
            if icons:
                # Invalidate any existing theme cache, without rebuilding shared data.
                os.utime(menu.parent.parent / "icons/hicolor", follow_symlinks=False)
            if menu.exists():
                staged_menu.replace(menu)
            else:
                os.link(staged_menu, menu)
        except OSError:
            for path, target in reversed(created):
                if path.parent.resolve() == path.parent and path.is_symlink() and path.readlink() == target:
                    path.unlink()
            if installed:
                lib.rename(staging)
            if previous.exists():
                previous.rename(lib)
            raise


def detach_clients(home, data, lib):
    # The profile and manually installed extensions belong to the editor.
    registration = home / ".mozilla/native-messaging-hosts/org.layout_switcher.firefox.json"
    if (registration.resolve() == registration and registration.is_file()
            and registration.stat().st_nlink == 1 and registration.stat().st_size < 16384):
        try:
            config = json.loads(registration.read_bytes())
        except (ValueError, UnicodeError):
            config = None
        # A previous installation can leave its original native-host label.
        # Require the exact same executable, extension and complete key set.
        expected = {"name": "org.layout_switcher.firefox", "type": "stdio",
                    "path": str(lib / NAME),
                    "allowed_extensions": ["layout-switcher@layout-switcher.local"]}
        if any(config == dict(expected, description=name) for name in (BRAND, LEGACY_BRAND)):
            registration.unlink()
    parent = data / NAME / "code-extensions"
    link = parent / "code"
    if (parent.resolve() == parent and link.is_symlink()
            and link.readlink() == lib / "integrations/code"):
        link.unlink()


def apply(action, home, lib):
    link = home / ".local/bin" / NAME
    data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share")
    config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    profile = config / NAME
    menu = data / "applications" / DESKTOP
    autostart = config / "autostart" / DESKTOP
    for path in (lib, link.parent, menu.parent, profile, autostart.parent):
        require(path.resolve() == path, f"Нужен абсолютный путь без символических ссылок — {path}")
    info = verify(PACKAGE)
    installed = verify(lib) if lib.exists() else None
    owned = installed is not None and installed["format"] >= 3
    icons = {}
    if owned or (action == "install" and info["format"] >= 3):
        icons = icon_links(lib, data, owned)
    if os.path.lexists(link):
        require(lib.exists() and link.is_symlink() and link.readlink() == lib / NAME,
                f"Существующая команда не принадлежит установщику — {link}")
    if os.path.lexists(menu):
        regular(menu)
        require(lib.exists() and menu.read_text() in (
                    desktop(lib, lib / NAME), desktop(lib, lib / NAME, force_quote=True)),
                f"Существующий пункт меню не принадлежит установщику — {menu}")
    if action == "install":
        require(cli(PACKAGE / NAME, "--version") == BRAND + " " + info["version"],
                "Версия программы не соответствует пакету")
        require(not owned or info["format"] >= 3, "Сначала удалите более новую версию")
        install(lib, link, menu, FORMATS[info["format"]], icons)
        print(f"Установлен {BRAND} {info['version']} ({info['commit'][:12]})")
        print(f"Команда запуска — {link} show")
        return
    if not lib.exists() and action == "uninstall":
        print("Локальная копия не установлена.")
        return
    binary = (lib if lib.exists() else PACKAGE) / NAME
    if os.path.lexists(autostart):
        regular(autostart)
        lines = autostart.read_text().splitlines()
        expected = next(s for s in desktop(PACKAGE, lib / NAME, force_quote=True).splitlines() if s.startswith("Exec="))
        require(lib.exists() and "X-Layout-Switcher-Managed=true" in lines
                and expected.removesuffix(" show") + " --autostart" in lines,
                f"Проверьте стороннюю запись автозапуска — {autostart}")
    stop(binary)
    if autostart.exists() or cli(binary, "get", "autostart") == "true":
        cli(binary, "reset", "autostart")
    if lib.exists():
        if installed["format"] >= 2:
            detach_clients(home, data, lib)
        if icons:
            for path, target in icon_links(lib, data, owned).items():
                remove_link(path, target)
        if icons and (data / "icons/hicolor").is_dir():
            os.utime(data / "icons/hicolor", follow_symlinks=False)
        remove_link(link, lib / NAME)
        menu.unlink(missing_ok=True)
        names = installed["sha256"]
        directories = {parent for name in names for parent in Path(name).parents if parent != Path(".")}
        for name in (*names, MANIFEST):
            (lib / name).unlink()
        for directory in sorted(directories, key=lambda p: len(p.parts), reverse=True):
            (lib / directory).rmdir()
        lib.rmdir()
    if action == "purge":
        purge(profile)
        print("Программа и файлы её профиля удалены.")
    else:
        print(f"Программа удалена. Профиль сохранён в {profile}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "uninstall", "purge"),
                        help="Установить или обновить, удалить программу, удалить вместе с профилем")
    args = parser.parse_args()
    require(os.geteuid() != 0, "Используйте обычную учётную запись без sudo")
    home = Path(os.environ["HOME"])
    require(home.is_absolute() and home.resolve() == home and home.is_dir()
            and home.stat().st_uid == os.geteuid(), "Проверьте путь HOME и владельца каталога")
    os.umask(0o077)
    lib = home / ".local/lib" / NAME
    require(lib.parent.resolve() == lib.parent, "Ссылка в пути установки")
    lib.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lib.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        apply(args.action, home, lib)
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, TypeError, ValueError, sp.SubprocessError) as error:
        sys.exit(f"Операция остановлена. {error}")
