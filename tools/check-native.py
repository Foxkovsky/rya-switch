"""Run real clients on native Cinnamon Wayland in a disposable Mint 27 KVM guest.

Use trusted local inputs: a bootable kernel matching uname -r and a directory
unpacked from a RЯ Switch tar.gz. Neither file is executed by the host.
For IBus, add --system-input xed --system-input chromium, etc. Each selected
client gets its own boot. Qt uses the IBus plugin with PyQt5 or PySide6.
"""
import argparse
import json
from pathlib import Path
import re
import runpy
import subprocess as sp
import sys
import tempfile
import time

TOOLS = Path(__file__).resolve().parent
DESK = runpy.run_path(str(TOOLS / "check-editor.py"))
require = DESK["require"]
CHORDS = {"switch": ["ctrl", "shift", "alt", "j"], "undo": ["ctrl", "shift", "alt", "k"],
          "save": ["ctrl", "s"], "all": ["ctrl", "a"], "space": ["spc"], "clear": ["backspace"],
          "leftshift": ["shift"], "rightshift": ["shift_r"], "holdleft": ["shift"], "y": ["y"]}


def qmp(vm, name, **args):
    vm.stdin.write(json.dumps({"execute": name, "arguments": args}) + "\n")
    vm.stdin.flush()
    while True:
        reply = json.loads(vm.stdout.readline())
        require("error" not in reply, str(reply))
        if "return" in reply:
            return


def press(vm, name):
    keys = [name] if name in set("sghbdtnvelowr") else CHORDS[name]
    for down, ordered in [(True, keys), (False, reversed(keys))]:
        for key in ordered:
            event = {"type": "key", "data": {"down": down, "key": {"type": "qcode", "data": key}}}
            qmp(vm, "input-send-event", events=[event])
            time.sleep(.4 if down and name == "holdleft" else .018)


def edge(vm, code, down):
    # Synthetic key positions only. No shell, text, file access or host input channel.
    names = {9: "esc", 10: "1", 11: "2", 12: "3", 13: "4", 22: "backspace", 23: "tab", 37: "ctrl",
             48: "apostrophe", 50: "shift", 59: "comma", 64: "alt", 65: "spc", 113: "left", 115: "end"}
    for offset, row in [(24, "qwertyuiop"), (38, "asdfghjkl"), (52, "zxcvbnm")]:
        names.update(enumerate(row, offset))
    event = {"type": "key", "data": {"down": down, "key": {"type": "qcode", "data": names[code]}}}
    qmp(vm, "input-send-event", events=[event])


def drive(vm, workspace, log):
    require("QMP" in json.loads(vm.stdout.readline()), "Missing QMP greeting")
    qmp(vm, "qmp_capabilities")
    deadline = time.monotonic() + 110
    plugged = False
    last = 0
    while vm.poll() is None:
        require(time.monotonic() < deadline, "VM timeout")
        text = log.read_text(errors="replace")
        if not plugged and "CINNAMON UP\n" in text:
            # Hotplug after the compositor has opened its native seat.
            qmp(vm, "device_add", driver="virtio-keyboard-pci", id="qa-key")
            qmp(vm, "device_add", driver="virtio-mouse-pci", id="qa-mouse")
            plugged = True
        steps = re.findall(r"^QASTEP (\d+) ([a-z]+[0-9]*)\n", text, re.M)
        while len(steps) > last:
            seq, name = steps[last]
            last += 1
            require(plugged and int(seq) == last < 1600, "Unexpected input request")
            DESK["ensure_desktop"](workspace)
            if name.startswith(("up", "down")):
                edge(vm, int(name.removeprefix("up").removeprefix("down")), name.startswith("down"))
            else:
                press(vm, name)
        time.sleep(.008)


def boot(image, kernel, workspace, language, browser, app, system_input):
    DESK["ensure_desktop"](workspace)
    log = Path.cwd() / "serial.log"
    log.touch(exist_ok=False)
    disk = str(image / "usr.sfs").replace(",", ",,")
    cmd = ["qemu-system-x86_64", "-no-user-config", "-nodefaults", "-display", "none", "-nic", "none",
           "-monitor", "none", "-no-reboot", "-qmp", "stdio", "-serial", "file:serial.log", "-enable-kvm",
           "-cpu", "host", "-smp", "2", "-m", "2048" if (browser or app) else "1536", "-device", "virtio-vga",
           "-kernel", kernel, "-initrd", image / "initrd",
           "-drive", f"if=virtio,file={disk},format=raw,readonly=on",
           "-append", "quiet console=ttyS0 console=tty0 panic=1 rdinit=/init systemd.unit=qa-monitor.service "
                      "systemd.show_status=false systemd.log_target=console systemd.log_level=err "
                      "systemd.gpt_auto=0 systemd.getty_auto=no" + (" layoutqa.language=1" if language else "")
                      + (" layoutqa.browser=1" if browser else "") + (" layoutqa.app=" + app if app else "")
                      + (" layoutqa.ibus=1" if system_input else "")]
    with DESK["process"](cmd, stdin=sp.PIPE, stdout=sp.PIPE, text=True) as vm:
        drive(vm, workspace, log)
    text = log.read_text(errors="replace")
    for line in text.splitlines():
        qt_detail = system_input and line.startswith(("Qt ", "Пароль без изменений "))
        sample = app and "'" in line and any(k in line for k in ("ru", "us"))
        if line.startswith("QA ") or qt_detail or (sample and not line.startswith(("Gjs-", "(", "["))):
            print(line)
    if app:
        label = "IBus " + app if system_input else app
        require(vm.returncode == 0 and f"QA PASS {label}\n" in text, "Guest failed\n" + text[-2000:])
        return
    require(vm.returncode == 0 and text.count("QA SAVED ") == (5 if browser else 4 if language else 7)
            and (not browser or "QA FIREFOX s us" in text)
            and "\nQA PASS\n" in text,
            "Guest failed\n" + text[-2000:])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--kernel", required=True, type=Path)
    parser.add_argument("--language", action="store_true", help="Два процесса Xed, Shift и три раскладки")
    parser.add_argument("--browser", action="store_true", help="Дополнительно проверить Xed → Firefox → Xed")
    parser.add_argument("--app", action="append", choices=["xed", "code", "velocitty", "writer", "firefox"],
                        help="Отдельный запуск ВМ для каждого указанного приложения")
    parser.add_argument("--system-input", action="append",
                        choices=["xed", "firefox", "chromium", "code", "qt5", "qt6", "chatgpt"],
                        help="Метод IBus в обычном клиенте Wayland. Повторите ключ для нескольких клиентов")
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    require(not args.app or not (args.browser or args.language), "Use --app separately")
    require(not args.system_input or not (args.browser or args.language or args.app),
            "Use --system-input separately")
    clients = args.system_input or args.app or [None]
    args.language = args.language or args.browser
    package = args.package.resolve(strict=True)
    kernel = args.kernel.resolve(strict=True)
    if args.workspace:
        return boot(package, kernel, args.workspace, args.language, args.browser, clients[0], bool(args.system_input))
    require(kernel.is_file() and (package / "build.json").is_file(), "Invalid kernel or package")
    with tempfile.TemporaryDirectory(prefix="layout-guest-") as root:
        base = Path(root).resolve()
        image = base / "image"
        image.mkdir()
        options = ["--browser"] if args.browser else []
        if args.app or args.system_input:
            options = ["--app"] if args.app else ["--system-input"]
        sp.run(["bash", TOOLS / "native/prepare.sh", package, *options, *(args.system_input or [])],
               cwd=image, check=True, timeout=180)
        for idx, app in enumerate(clients):
            work = base / str(idx)
            work.mkdir()
            extra = ["--kernel", str(kernel), *options] + ([app] if app else [])
            if args.language:
                extra.append("--language")
            DESK["isolated"](work, image, False, script=__file__, extra=extra, timeout=125)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError, KeyError, ValueError) as error:
        sys.exit(f"Проверка прервана. {error}")
