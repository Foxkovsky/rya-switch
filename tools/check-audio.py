"""F05. Test PCM markers on a private software-only PipeWire graph, never on a host device.
python3 -B tools/check-audio.py /absolute/path/to/layout-switcher
"""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import runpy
import struct
import subprocess as sp
import tempfile
import time
import wave

apps = runpy.run_path(str(Path(__file__).with_name("check-apps.py")))
QA = apps["X"]
need, wait, process = QA["require"], QA["wait_until"], QA["process"]
EVENTS = ("ru", "en", "undo", "key", "auto", "typo", "convert", "expand")


def sample(event, i):
    path = Path.cwd() / (event + ".wav")
    # Distinct diagnostic square pulses at a fixed rate, 100 ms of stereo PCM.
    level = 400 + i * 271
    pulse = struct.pack("<hh", level, -level) * 24 + struct.pack("<hh", -level, level) * 24
    with wave.open(str(path), "wb") as w:
        w.setparams((2, 2, 48000, 0, "NONE", ""))
        w.writeframes(pulse * 100)
    return path, pulse * 8


def exercise(binary, monitor, recording, env):
    def cli(*args, ok=True, environ=env):
        result = sp.run([binary, *args], env=environ, capture_output=True, timeout=12, text=True)
        need((result.returncode == 0) == ok, "Ошибка команды " + " ".join(map(str, args)))
        return (result.stdout if ok else result.stderr).strip()

    def capture(action, *events, system=False):
        time.sleep(.25)
        start = recording.stat().st_size
        action()
        def received():
            with recording.open("rb") as stream:
                stream.seek(start)
                return stream.read()
        if system:
            wait(lambda: any(received()), "Системный сигнал")
        elif events:
            wait(lambda: all(markers[e] in received() for e in events), "PCM " + str(events))
        else:
            time.sleep(.6)
            need(not any(received()), "Выключенный сигнал попал на виртуальный выход")
        need(monitor.poll() is None and len(received()) > 0, "Виртуальный монитор недоступен")
        if not system:
            need({e for e in markers if markers[e] in received()} == set(events),
                 "Сработал другой сигнал вместо " + str(events))

    need(cli("status") == "Остановлен", "Профиль занят")
    markers = {}
    for i, event in enumerate(EVENTS):
        path, markers[event] = sample(event, i)
        cli("set", "sound-" + event, path)
        capture(lambda: cli("sound", event), event)
    print("F05 · Прослушаны восемь разных PCM WAV на виртуальном выходе", flush=True)
    cli("set", "sound-key", "off")
    capture(lambda: cli("sound", "key"))
    cli("reset", "sound-key")
    need(cli("get", "sound-key") == "system", "Сброс сигнала")
    capture(lambda: cli("sound", "key"), system=True)
    truncated = Path.cwd() / "bad.wav"
    truncated.write_bytes(b"RIFF")
    cli("set", "sound-key", truncated)
    need("WAV" in cli("sound", "key", ok=False), "Повреждённый файл")
    missing = dict(env, PULSE_SERVER="unix:" + env["XDG_RUNTIME_DIR"] + "/unavailable",
                   PIPEWIRE_REMOTE="missing")
    need("устройство" in cli("sound", "ru", ok=False, environ=missing), "Недоступный выход")
    print("F05 · Отключение, сброс, системная тема, повреждённый WAV и отказ сервера", flush=True)

    def set_value(key, value):
        cli("set", key, value)
        cli("status")  # force an immediate reload in the resident service

    cli("set", "notifications", "false")
    cli("set", "sounds", "true")
    cli("set", "sound-key", Path.cwd() / "key.wav")
    cli("put", "hotkeys", "undo", "<Control><Alt><Shift>k")
    cli("put", "hotkeys", "convert", "<Control><Alt><Shift>j")
    cli("put", "expansions", "abbr", "expanded")
    cli("set", "double-space", "true")
    target = Path.cwd() / "layout-test-audio.txt"
    target.touch(exist_ok=False)
    command = [binary, "run", "--", "xed", "--standalone", target]
    with process([binary, "--serve"], env=env) as app:
        wait(lambda: f"PID {app.pid}" in cli("status"), "Служба переключения")
        trace = Path("xed.log")
        with apps["launched"](command, env, trace) as editor:
            k = apps["Keyboard"](editor, None, trace)
            try:
                wait(k.focused, "Скрытый Xed")
                time.sleep(.45)
                capture(lambda: k.prepare(1), "ru")
                capture(lambda: k.prepare(0), "en")
                set_value("sound-ru", "off")
                capture(lambda: k.prepare(1))
                capture(lambda: k.prepare(0), "en")
                set_value("sounds", "false")
                capture(lambda: k.prepare(1))
                capture(lambda: k.prepare(0))
                set_value("sounds", "true")
                capture(lambda: k.type([42]), "key")
                set_value("sound-key", "off")
                capture(lambda: k.type(apps["GHBDTN"][1:] + [65]), "auto")
                wait(lambda: k.group() == 1, "Язык после замены")
                capture(lambda: k.type([45], [37, 64, 50]), "undo", "en")
                k.type([39], [37])
                wait(lambda: target.read_text().rstrip("\n") == "ghbdtn ", "Текст после отмены")
                capture(lambda: k.type([65]), "typo")  # second space becomes a comma
                capture(lambda: k.type([38, 56, 56, 27, 65]), "expand")  # abbr + space
                capture(lambda: k.type([44], [37, 64, 50]), "convert")
                need(k.focused(), "Потерян фокус Xed")
                print("F05 · Xed, RU, EN, клавиша, исправление, отмена, опечатка, шаблон, преобразование")
            finally:
                k.x.XCloseDisplay(k.display)
        cli("stop")
        need(app.wait(timeout=4) == 0, "Не завершена служба")


def probe(binary, workspace):
    runtime = QA["ensure_desktop"](workspace)
    sp.run(["setxkbmap", "-option", "", "-layout", "us,ru"], check=True)
    pulse = runtime / "pulse" / "native"
    pw = runtime / "pipewire-0"
    need(not pw.exists() and not pulse.exists(), "Нужны новые частные сокеты")
    with QA["private_bus"](runtime, "session"), QA["private_bus"](runtime, "system"), ExitStack() as stack:
        # The policy profile links streams only. No ALSA/Bluetooth/video monitor.
        env = dict(os.environ, GDK_BACKEND="x11", XDG_SESSION_TYPE="x11", NO_AT_BRIDGE="1",
                   GSETTINGS_BACKEND="memory", PIPEWIRE_RUNTIME_DIR=str(runtime),
                   PIPEWIRE_REMOTE="pipewire-0", PULSE_SERVER=f"unix:{pulse}",
                   PULSE_RUNTIME_PATH=str(pulse.parent), GIO_USE_VFS="local")
        log = stack.enter_context(Path("audio.log").open("wb"))

        def launch(*args, stdout=log):
            return stack.enter_context(process(args, env=env, stdout=stdout, stderr=log))

        server = launch("pipewire")
        wait(lambda: pw.is_socket() and server.poll() is None, "Изолированный PipeWire")
        policy = launch("wireplumber", "--profile=policy")
        bridge = launch("pipewire-pulse")
        wait(lambda: pulse.is_socket() and bridge.poll() is None, "Изолированный Pulse")
        time.sleep(.6)
        need(policy.poll() is None, "Отдельный менеджер потоков")

        def pactl(*cmd):
            return sp.check_output(["pactl", "--server=" + env["PULSE_SERVER"], *cmd],
                                   text=True, timeout=5, env=env, stderr=log).strip()

        name = "layout-test"
        pactl("load-module", "module-null-sink", "sink_name=" + name, "rate=48000", "channels=2")
        wait(lambda: name + ".monitor" in pactl("list", "short", "sources"), "Виртуальный выход")
        need(all(row.split()[1] in (name, "auto_null") for row in pactl("list", "short", "sinks").splitlines()),
             "Неожиданный аудиовыход")
        env["PULSE_SINK"] = name
        recording = Path("monitor.raw")
        output = stack.enter_context(recording.open("xb"))
        monitor = launch("parec", "--raw", "--format=s16le", "--rate=48000", "--channels=2",
                         "--latency-msec=10", "--device=" + name + ".monitor", stdout=output)
        wait(lambda: recording.stat().st_size >= 9600, "Поток PCM")
        exercise(binary, monitor, recording, env)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    if args.workspace:
        probe(binary, args.workspace)
    else:
        with tempfile.TemporaryDirectory(prefix="layout-audio-") as tmp:
            QA["isolated"](Path(tmp).resolve(), binary, False, script=__file__, timeout=100)
