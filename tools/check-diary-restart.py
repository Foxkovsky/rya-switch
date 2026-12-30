"""Verify opt-in and cleanup across real service restarts in two disposable XDG profiles."""
import argparse
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile

desk = runpy.run_path(str(Path(__file__).with_name("check-editor.py")))
require, wait = desk["require"], desk["wait_until"]
MARK = "LS-SYNTHETIC-CHECK"


class Profile:
    def __init__(self, binary, name):
        self.binary = binary
        self.home = Path.cwd() / name
        self.home.mkdir(mode=0o700)
        self.env = dict(os.environ, HOME=str(self.home), XDG_CONFIG_HOME=str(self.home / "cfg"),
                        XDG_DATA_HOME=str(self.home / "data"), XDG_CACHE_HOME=str(self.home / "cache"),
                        XDG_STATE_HOME=str(self.home / "state"), GDK_BACKEND="x11",
                        GIO_USE_VFS="local", NO_AT_BRIDGE="1", GTK_IM_MODULE="simple")
        self.note = f"{MARK} diary {name}"
        self.history = f"{MARK} clipboard {name}"
        self.password = f"{MARK} password {name}"

    def cli(self, *args, line="", ok=True, reveal=False):
        run = sp.run([self.binary, *args], input=line, capture_output=True, text=True,
                     cwd=self.home, env=self.env, timeout=6)
        require((run.returncode == 0) == ok, f"Неверный результат команды {args}")
        require(MARK not in run.stderr and (reveal or MARK not in run.stdout),
                "Контрольная метка в диагностике")
        return run.stdout.strip()

    def check(self, count, enabled=False, automatic=False, protected=False):
        status = json.loads(self.cli("diary", "status"))
        require([status[k] for k in ("entries", "enabled", "automatic", "protected")]
                == [count, enabled, automatic, protected], "Неожиданное состояние дневника")
        require(self.cli("history", "get", "1", reveal=True) == self.history,
                "При изменении дневника пострадала независимая история")
        require(self.cli("get", "diary-on-copy") == str(automatic).lower(), "Согласие изменилось")

    @contextmanager
    def running(self):
        require(self.cli("status") == "Остановлен", "Нужен новый экземпляр")
        with tempfile.TemporaryFile() as logs, desk["process"](
            [self.binary, "--serve"], env=self.env, cwd=self.home,
            stdout=logs, stderr=sp.STDOUT, stdin=sp.DEVNULL,
        ) as service:
            wait(lambda: f"PID {service.pid}" in self.cli("status"), "Запуск службы")
            try:
                yield service.pid
            finally:
                self.cli("stop")
                require(service.wait(timeout=6) == 0, "Сбой при остановке")
                logs.seek(0)
                require(MARK.encode() not in logs.read(), "Контрольная метка в журнале")

    def no_leaks(self):
        for path in self.home.rglob("*"):
            if path.is_file() and not path.is_symlink():
                require(MARK.encode() not in path.read_bytes(), "Открытый текст в профиле")


def test(workspace, binary):
    runtime = desk["ensure_desktop"](workspace)
    with desk["private_bus"](runtime, "session"), desk["private_bus"](runtime, "system"):
        profiles = [Profile(binary, name) for name in ("alpha", "beta")]
        a, b = profiles
        for phase in range(4):
            with ExitStack() as stack:
                pids = {stack.enter_context(p.running()) for p in profiles}
                require(len(pids) == 2, "Службы профилей совпали")
                for p in profiles:
                    c = p.cli
                    if phase == 0:
                        c("history", "enable")
                        c("set", "history-persist", "true")
                        c("history", "add", line=p.history)
                        p.check(0)
                        c("set", "diary-on-copy", "true", ok=False)
                        c("diary", "add", line=p.note, ok=False)
                        c("diary", "enable")
                        c("set", "diary-on-copy", "true")
                        c("diary", "add", line=p.note)
                        c("diary", "password", line=p.password)
                        p.check(1, True, True, True)
                        c("diary", "disable")
                        c("diary", "add", line=p.note, ok=False)
                    if phase in (0, 1):
                        p.check(1, protected=True)
                    if phase == 1:
                        c("diary", "add", line=p.note, ok=False)
                        c("diary", "get", "1", line="invalid phrase", ok=False)
                        require(c("diary", "get", "1", line=p.password, reveal=True) == p.note,
                                "Нарушена изоляция профилей")
                        p.check(1, protected=True)
                        c("diary", "enable")
                        p.check(1, True, False, True)
                        if p is a:
                            c("diary", "clear", line="invalid phrase", ok=False)
                            c("diary", "clear", line=p.password)
                            c("diary", "disable")
                        else:
                            c("set", "diary-on-copy", "true")
                            c("diary", "reset", ok=False)
                            p.check(1, True, True, True)
                            c("diary", "reset", "--confirm")
                    if phase >= 2:
                        p.check(0, protected=(p is a and phase == 2))
                        c("diary", "get", "1", line=p.password, ok=False)
                        c("diary", "add", line=p.note, ok=False)
                        if phase == 2 and p is a:
                            c("diary", "reset", "--confirm")
                    p.no_leaks()
        print("Два профиля, по четыре запуска. Запись после выключения отклонена, при повторном "
              "включении нужно новое согласие. После очистки и сброса история сохранилась.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    path = args.binary.resolve(strict=True)
    if args.workspace:
        test(args.workspace, path)
    else:
        with tempfile.TemporaryDirectory(prefix="layout-restart-") as tmp:
            desk["isolated"](Path(tmp), path, False, script=__file__, timeout=65)
