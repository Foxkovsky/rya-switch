"""Verify protected transfer, RTF in Writer and clean removal on a private GTK desktop."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile

tools = Path(__file__).resolve().parent
desk = runpy.run_path(str(tools / "check-editor.py"))
need = desk["require"]


def check(package, workspace):
    runtime = desk["ensure_desktop"](workspace)
    os.environ.update(GDK_BACKEND="x11", NO_AT_BRIDGE="1", PULSE_SERVER=f"unix:{runtime}/none",
                      PIPEWIRE_REMOTE="missing", GSETTINGS_BACKEND="memory", SAL_USE_VCLPLUGIN="svp")
    sample = "Тестовая строка {\\fonttbl} 🙂 English"
    key = "synthetic local secret 1\n"
    backup = "synthetic backup secret 2"
    profile = Path(os.environ["XDG_CONFIG_HOME"]) / "layout-switcher"
    binary = Path.home() / ".local/bin/layout-switcher"

    def cli(*args, value="", ok=True):
        result = sp.run([binary, "diary", *args], input=value, capture_output=True, text=True, timeout=6)
        need((result.returncode == 0) == ok, "Ошибка команды " + args[0])
        if not ok:
            need(not result.stdout and sample not in result.stderr, "Вывод при отказе")
        return result.stdout.strip()

    def setup(action):
        sp.run([sys.executable, "-B", package / "install.py", action], check=True,
               timeout=12, stdout=sp.DEVNULL)

    with desk["private_bus"](runtime, "session"), desk["private_bus"](runtime, "system"):
        setup("install")
        try:
            need(not json.loads(cli("status"))["enabled"], "Запись включена при установке")
            cli("enable")
            cli("add", value=sample)
            cli("password", value=key)
            cli("get", "1", value=backup, ok=False)
            cli("clear", value=backup, ok=False)
            cli("rtf", "sample.rtf", value=key)
            cli("export", "sample.ls", value=key + backup)
            cli("clear", value=key)
            cli("import", "sample.ls", value=key + backup)
            need(cli("get", "1", value=key) == sample, "Защищённый перенос")
            sp.run(["libreoffice", "-env:UserInstallation=" + (Path.cwd() / "writer").as_uri(),
                    "--headless", "--convert-to", "txt:Text (encoded):UTF8", "sample.rtf"],
                   timeout=20, capture_output=True, check=True)
            need(sample in Path("sample.txt").read_text(encoding="utf-8-sig"), "Текст после Writer")
            setup("uninstall")
            setup("install")
            need(cli("get", "1", value=key) == sample, "Сохранность после установки")
            need((profile / "records/diary.guard").exists(), "Отсутствует защита чтения")
        finally:
            setup("purge")
        need(not profile.exists(), "Профиль не очищен")
        print("Проверены пароль, перенос, чтение Unicode и экранирования RTF в Writer, удаление и очистка")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.workspace:
        check(args.archive.resolve(), args.workspace)
    else:
        with tempfile.TemporaryDirectory(prefix="layout-journal-") as root:
            home = Path(root).resolve()
            package = runpy.run_path(str(tools / "check-install.py"))["unpack"](args.archive.resolve(), home)
            session = home / "session"
            session.mkdir(mode=0o700)
            desk["isolated"](session, package, False, script=__file__, timeout=45)
