"""Нагрузка на Xed под X11 и Cinnamon Wayland. Условия и расчёты в docs/latency.md."""
import argparse
from contextlib import ExitStack, nullcontext
import ctypes as c
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import signal
import statistics
import struct
import subprocess as sp
import sys
import tempfile
import time

spec = importlib.util.spec_from_file_location("editor", Path(__file__).with_name("check-editor.py"))
qa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qa)
require = qa.require
clock = time.monotonic_ns
CODES = dict(zip("1234567890qwertyuiopasdfghjklzxcvbnm \n",
                 [*range(10, 20), *range(24, 34), *range(38, 47), *range(52, 59), 65, 36], strict=True))

# A timing-only module for the test process. No key events, key values or text.
# GTK 3 exports the functions below, so only a C compiler and libc headers are needed.
TIMER = r"""
#include <stdint.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>
#include <fcntl.h>
typedef void *P;
typedef unsigned long Type;
extern Type gtk_widget_get_type(void), gtk_text_view_get_type(void);
extern P g_value_get_object(P), g_type_class_ref(Type), gtk_text_view_get_buffer(P);
extern void g_type_class_unref(P);
extern int g_type_check_instance_is_a(P,Type), gtk_text_view_get_editable(P);
extern unsigned g_signal_lookup(const char *, Type);
extern Type g_signal_add_emission_hook(unsigned,unsigned,int(*)(P,unsigned,P,P),P,P);
extern Type g_signal_connect_data(P,const char *,void(*)(P,P),P,P,int);
static int fd;
static char entering;
static P view, buffer;
static void mark(int64_t n) {
    if (write(fd,&n,sizeof n) != sizeof n) _exit(70);
}
static void changed(P b,P user) {
    if (view && b == buffer) {
        struct timespec t;
        clock_gettime(CLOCK_MONOTONIC,&t);
        mark((int64_t)t.tv_sec*1000000000+t.tv_nsec);
    }
}
static int focus(P hint,unsigned n,P values,P enter) {
    P w=g_value_get_object(values);
    if (!enter && w == view) { view=NULL; mark(-1); }
    if (enter && g_type_check_instance_is_a(w,gtk_text_view_get_type())
              && gtk_text_view_get_editable(w)) {
        view=w;
        if (!buffer) {
            buffer=gtk_text_view_get_buffer(w);
            g_signal_connect_data(buffer,"changed",changed,NULL,NULL,0);
        }
        mark(buffer == gtk_text_view_get_buffer(w) ? -2 : -1);
    }
    return 1;
}
void gtk_module_init(P argc,P argv) {
    const char *s=getenv("LOAD_TIMER_FD");
    if (!s || !getenv("AGENT_WORKSPACE_ID") || (fd=atoi(s))<3) return;
    unsetenv("LOAD_TIMER_FD");
    fcntl(fd,F_SETFD,FD_CLOEXEC);
    Type ty=gtk_widget_get_type();
    P klass=g_type_class_ref(ty);
    g_signal_add_emission_hook(g_signal_lookup("focus-in-event",ty),0,focus,&entering,NULL);
    g_signal_add_emission_hook(g_signal_lookup("focus-out-event",ty),0,focus,NULL,NULL);
    g_type_class_unref(klass);
}
"""


class Keyboard:
    def __init__(self, fd, editor, compositor, target):
        self.fd = fd
        self.times = []
        self.focus = False
        self.eol = None
        self.x = c.CDLL("libX11.so.6")
        self.test = c.CDLL("libXtst.so.6")
        self.x.XOpenDisplay.restype = c.c_void_p
        self.display = c.c_void_p(self.x.XOpenDisplay(None))
        require(self.display.value, "Нет дисплея Xvfb")
        self.editor, self.shell = editor, compositor
        self.test.XTestFakeKeyEvent.argtypes = [c.c_void_p, c.c_uint, c.c_int, c.c_ulong]

        def ready():
            self.read()
            if not self.focus:
                return False
            wid = sp.run(["xdotool", "getactivewindow"], capture_output=True, text=True).stdout.strip()
            if not wid.isdigit():
                return False
            props = sp.check_output(["xprop", "-id", wid, "_NET_WM_PID", "_NET_WM_NAME"], text=True)
            return (f" = {(compositor or editor).pid}\n" in props
                    and ("cinnamon" if compositor else target.name) in props)

        qa.wait_until(ready, "фокус Xed в тестовой сессии")
        # Xed may replace the initial focus proxy while loading a document.
        # Verify the active process, title and GTK focus again after loading.
        time.sleep(1)
        qa.wait_until(ready, "загрузка документа Xed")
        self.window = self.focus_id()
        require(self.window > 1 and ready() and self.window == self.focus_id(),
                "Нестабильный фокус перед началом ввода")

    def read(self):
        try:
            buf = os.read(self.fd, 65536)
        except BlockingIOError:
            return
        require(buf, "Датчик Xed отключился")
        for (t,) in struct.iter_unpack("=q", buf):
            if t < 0:
                self.focus = t == -2
            else:
                self.times.append(t)

    def focus_id(self):
        window, revert = c.c_ulong(), c.c_int()
        self.x.XGetInputFocus(self.display, c.byref(window), c.byref(revert))
        return window.value

    def send(self, code, down):
        self.read()
        wid = self.focus_id()
        require(self.focus and self.editor.poll() is None and (not self.shell or self.shell.poll() is None)
                and wid == self.window, f"Потерян фокус Xed (GTK {self.focus}, X11 {wid}/{self.window})")
        start = clock()
        require(self.test.XTestFakeKeyEvent(self.display, code, down, 0), "Сбой XTest")
        self.x.XFlush(self.display)
        return start

    def type(self, text, rate, timed=True):
        self.read()
        self.times.clear()
        start = clock()
        stamps = []
        for i, char in enumerate(text, 1):
            stamps.append(self.send(CODES[char], True))
            self.send(CODES[char], False)
            time.sleep(max(0, i / rate - (clock() - start) / 1e9))
        limit = clock() + 2_000_000_000
        while len(self.times) < len(text) and clock() < limit:
            self.read()
            time.sleep(0.0005)
        if not timed:
            return []
        require(len(self.times) == len(text), f"Изменений {len(self.times)}, ожидалось {len(text)}")
        delays = [(end - begin) / 1e6 for begin, end in zip(stamps, self.times, strict=True)]
        require(min(delays) >= 0, "Нарушена последовательность меток времени")
        return delays

    def save(self, target, expected):
        for code, down in [(37, True), (39, True), (39, False), (37, False)]:
            self.send(code, down)
            time.sleep(.035)  # Allow the nested compositor to deliver modifier changes.
        if self.eol is None:
            # Calibrate Xed's optional final LF once, on an unterminated warm-up line.
            qa.wait_until(lambda: target.read_text() in (expected, expected + "\n"), "прогрев Xed")
            self.eol = target.read_text()[len(expected):]
        qa.wait_until(lambda: target.read_text() == expected + self.eol,
                      f"точное совпадение файла из {len(expected)} знаков")


def snapshot(pids):
    usage = []
    for pid in pids:
        path = Path("/proc") / str(pid)
        stats = (path / "stat").read_text().rsplit(")", 1)[1].split()
        cpu = (int(stats[11]) + int(stats[12])) / os.sysconf("SC_CLK_TCK")
        rss = int(re.search(r"^Rss:\s+(\d+)", (path / "smaps_rollup").read_text(), re.M)[1])
        usage.append((cpu, round(rss / 1024, 2)))
    return clock(), usage


def p95(values):
    return round(sorted(values)[math.ceil(len(values) * .95) - 1], 3) if values else None


def measure(keys, pids, cli, target, quick):
    expected = "hello "
    warmup = keys.type(expected, 20)
    keys.save(target, expected)
    print(json.dumps(dict(warmup_space_ms=round(warmup[-1], 3),
                          warmup_rss=[r[1] for r in snapshot(pids)[1]])), flush=True)
    counter = 0
    for phase, rate, blocks, lines in [("idle", 0, 3, 0), ("normal", 10, 3, 2),
                                       ("fast", 40, 3, 10), ("cycles", 50, 12, 15)]:
        samples, boundaries, rows = [], [], []
        for i in range(2 if quick else blocks):
            count = 1 if quick else lines
            text = "".join(f"hello test {j:04} now\n" for j in range(counter, counter + count))
            start, before = snapshot(pids)
            if rate:
                delays = keys.type(text, rate)
                counter += count
            else:
                time.sleep(.25 if quick else 2)
            stop, after = snapshot(pids)
            if not rate:
                text = str(i + 1)
                delays = keys.type(text, 20)
            samples.extend(delays)
            boundaries.extend(ms for ch, ms in zip(text, delays, strict=True) if ch.isspace())
            elapsed = (stop - start) / 1e9
            cpu = [round(100 * (b[0] - a[0]) / elapsed, 2) for a, b in zip(before, after)]
            rows.append([round(elapsed, 3), p95(delays), cpu, [v[1] for v in after]])
            expected += text
            if phase == "cycles":
                for cmd in ("pause", "resume"):
                    if cli:
                        result = cli(cmd)
                        require(("Пауза" if cmd == "pause" else "Работает") in result, cmd)
                    keys.type("qqz ", 25, timed=False)
                    expected += "sample " if cli and cmd == "resume" else "qqz "
                keys.save(target, expected)
        if not rate:
            keys.type(" ", 20)
            expected += " "
        keys.save(target, expected)
        print(json.dumps(dict(phase=phase, count=len(samples), p50=round(statistics.median(samples), 3),
                              p95=p95(samples), peak=round(max(samples), 3), boundary=p95(boundaries),
                              rows=rows)), flush=True)
    return expected


def run(args, compositor):
    binary = args.binary
    if args.install and args.case == "active":
        # HOME was verified inside the private workspace. Never install on the host.
        sp.run([sys.executable, "-B", binary.with_name("install.py"), "install"],
               check=True, stdout=sp.DEVNULL, timeout=15)
        installed = (Path.home() / ".local/bin/layout-switcher").resolve()
        require(installed == Path.home() / ".local/lib/layout-switcher/layout-switcher",
                "Не подтверждён путь установки")
        for path in (binary, binary.with_name("liblayout_switcher.so")):
            require(path.read_bytes() == installed.with_name(path.name).read_bytes(),
                    "Установленная версия отличается от пакета")
        binary = installed
    mode = "wayland" if compositor else "x11"
    env = dict(os.environ, GDK_BACKEND=mode, XDG_SESSION_TYPE=mode)
    if compositor:
        env.pop("DISPLAY")
        env["WAYLAND_DISPLAY"] = "wayland-0"
    target = Path.cwd() / "load.txt"
    target.touch(exist_ok=False)
    timer = Path.cwd() / "timer.so"
    sp.run(["cc", "-O2", "-shared", "-fPIC", "-x", "c", "-", "-o", timer],
           input=TIMER, text=True, timeout=20, check=True)

    def cli(*command):
        return sp.check_output([binary, *command], env=env, text=True, timeout=5).strip()

    def start():
        service = stack.enter_context(qa.process([binary, "--serve"], env=env))
        qa.wait_until(lambda: f"PID {service.pid}" in cli("status"), "Запуск Layout Switcher")
        return service

    with ExitStack() as stack:
        command = ["xed", "--standalone", target]
        service = None
        if args.case == "active":
            require(cli("status") == "Остановлен", "Профиль занят")
            cli("set", "notifications", "false")
            cli("put", "expansions", "qqz", "sample")
            cli("put", "expansions", "sample", "twice")
            service = start()
            command = [binary, "run", "--"] + command
        rd, wr = os.pipe2(os.O_NONBLOCK | os.O_CLOEXEC)
        stack.callback(os.close, rd)
        editor_env = dict(env, GTK_MODULES=str(timer), LOAD_TIMER_FD=str(wr))
        try:
            editor = stack.enter_context(qa.process(command, env=editor_env, pass_fds=(wr,), stderr=sp.DEVNULL))
        finally:
            os.close(wr)
        keys = Keyboard(rd, editor, compositor, target)
        stack.callback(keys.x.XCloseDisplay, keys.display)
        maps = Path(f"/proc/{editor.pid}/maps").read_text()
        module = str(binary.with_name("liblayout_switcher.so").resolve())
        require((module in maps if service else "liblayout_switcher.so" not in maps), "Неверный набор модулей")
        pids = [editor.pid] + ([service.pid] if service else [])
        print(json.dumps(dict(mode=mode, case=args.case, rss=[r[1] for r in snapshot(pids)[1]])), flush=True)
        expected = measure(keys, pids, cli if service else None, target, args.quick)
        if not service:
            return
        profile = cli("list", "expansions")
        for reason in ("stop", "SIGKILL"):
            if reason == "stop":
                cli("stop")
                require(service.wait(timeout=4) == 0, "Ошибка выхода")
            else:
                service.kill()
                require(service.wait(timeout=4) == -signal.SIGKILL, "Не подтверждён SIGKILL")
            require(cli("status") == "Остановлен", "Остался процесс")
            keys.type("qqz ", 25)
            expected += "qqz "
            keys.save(target, expected)
            service = start()
            require(f"PID {service.pid}" in cli("start"), "Повторный запуск изменил PID")
            require(cli("list", "expansions") == profile and cli("get", "notifications") == "false",
                    "Не восстановились параметры")
            keys.type("qqz ", 25, timed=False)
            expected += "sample "
            keys.save(target, expected)
            print(json.dumps(dict(recovery=reason, count=len(expected), single=True)), flush=True)
        cli("stop")
        require(service.wait(timeout=4) == 0, "Ошибка остановки")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--case", choices=["control", "active", "both"], default="both")
    parser.add_argument("--mode", choices=["x11", "wayland", "both"], default="both")
    parser.add_argument("--quick", action="store_true", help="Короткая проверка сценария")
    parser.add_argument("--install", action="store_true", help="Установить пакет внутри временного профиля")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    parser.add_argument("--cinnamon", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    require(args.binary.is_absolute() and os.access(args.binary, os.X_OK), "Нужен абсолютный путь к программе")
    args.binary = args.binary.resolve()
    if args.workspace:
        runtime = qa.ensure_desktop(args.workspace)
        sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
        with qa.cinnamon_desktop(runtime) if args.cinnamon else nullcontext() as shell:
            if shell:
                time.sleep(1.5)
            run(args, shell)
        return
    files = [args.binary, args.binary.with_name("liblayout_switcher.so")]
    print(json.dumps(dict(version=sp.check_output([args.binary, "--version"], text=True).strip(),
                          sha256=[hashlib.sha256(f.read_bytes()).hexdigest() for f in files],
                          quick=args.quick, install=args.install, mode=args.mode, case=args.case)), flush=True)
    for mode in ("x11", "wayland"):
        for case in ("control", "active"):
            if args.mode not in ("both", mode) or args.case not in ("both", case):
                continue
            with tempfile.TemporaryDirectory(prefix="layout-load-") as tmp:
                extra = ["--case", case] + (["--quick"] if args.quick else [])
                if args.install:
                    extra.append("--install")
                qa.isolated(Path(tmp).resolve(), args.binary, mode == "wayland",
                            script=__file__, extra=extra, timeout=200)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError, KeyError, ValueError) as error:
        sys.exit(f"Проверка прервана — {error}")
