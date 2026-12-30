"""Run Xed on native Cinnamon Wayland in a disposable Mint 27 KVM guest.

Use trusted local inputs: a bootable kernel matching uname -r and a directory
unpacked from a Layout Switcher tar.gz. Neither file is executed by the host.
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


def drive(vm, workspace, log):
    require("QMP" in json.loads(vm.stdout.readline()), "Missing QMP greeting")
    qmp(vm, "qmp_capabilities")
    deadline = time.monotonic() + 85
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
        steps = re.findall(r"^QASTEP (\d+) ([a-z]+)\n", text, re.M)
        if len(steps) > last:
            seq, name = steps[last]
            last += 1
            require(plugged and int(seq) == last == len(steps) and last < 120, "Unexpected input request")
            DESK["ensure_desktop"](workspace)
            press(vm, name)
        time.sleep(.02)


def boot(image, kernel, workspace, language, browser):
    DESK["ensure_desktop"](workspace)
    log = Path.cwd() / "serial.log"
    log.touch(exist_ok=False)
    disk = str(image / "usr.sfs").replace(",", ",,")
    cmd = ["qemu-system-x86_64", "-no-user-config", "-nodefaults", "-display", "none", "-nic", "none",
           "-monitor", "none", "-no-reboot", "-qmp", "stdio", "-serial", "file:serial.log", "-enable-kvm",
           "-cpu", "host", "-smp", "2", "-m", "2048" if browser else "1536", "-device", "virtio-vga",
           "-kernel", kernel, "-initrd", image / "initrd",
           "-drive", f"if=virtio,file={disk},format=raw,readonly=on",
           "-append", "quiet console=ttyS0 console=tty0 panic=1 rdinit=/init systemd.unit=qa-monitor.service "
                      "systemd.show_status=false systemd.log_target=console systemd.log_level=err "
                      "systemd.gpt_auto=0 systemd.getty_auto=no" + (" layoutqa.language=1" if language else "")
                      + (" layoutqa.browser=1" if browser else "")]
    with DESK["process"](cmd, stdin=sp.PIPE, stdout=sp.PIPE, text=True) as vm:
        drive(vm, workspace, log)
    text = log.read_text(errors="replace")
    for line in text.splitlines():
        if line.startswith("QA "):
            print(line)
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
    parser.add_argument("--workspace", help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.language = args.language or args.browser
    package = args.package.resolve(strict=True)
    kernel = args.kernel.resolve(strict=True)
    if args.workspace:
        return boot(package, kernel, args.workspace, args.language, args.browser)
    require(kernel.is_file() and (package / "build.json").is_file(), "Invalid kernel or package")
    with tempfile.TemporaryDirectory(prefix="layout-guest-") as root:
        base = Path(root).resolve()
        image = base / "image"
        image.mkdir()
        options = ["--browser"] if args.browser else []
        sp.run(["bash", TOOLS / "native/prepare.sh", package, *options], cwd=image, check=True, timeout=180)
        extra = ["--kernel", str(kernel), *options] + (["--language"] if args.language else [])
        DESK["isolated"](base, image, False, script=__file__, extra=extra, timeout=105)


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, sp.SubprocessError, KeyError, ValueError) as error:
        sys.exit(f"Проверка прервана. {error}")
