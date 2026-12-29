"""Test the release CLI with two unprivileged UIDs in a disposable Linux VM.

Use a trusted local binary and a trusted bootable kernel with initramfs support.
QEMU receives no host drives, shared folders, UI or network interface.
"""
import argparse
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import tempfile


INIT = r"""#!/bin/sh
export PATH=/bin LANG=C
busybox mount -t devtmpfs none /dev
busybox mount -t proc none /proc
if /bin/sh -e /probe; then echo USERS-PASS; else echo USERS-FAIL; fi
busybox poweroff -f
"""

PROBE = r"""
as_uid() {
    uid="$1"
    shift
    HOME="/users/$uid" XDG_CONFIG_HOME="/users/$uid" \
        /bin/setpriv --reuid="$uid" --regid="$uid" --clear-groups --no-new-privs "$@"
}
for uid in 1001 1002; do
    busybox mkdir "/users/$uid"
    busybox chown "$uid:$uid" "/users/$uid"
    busybox chmod 755 "/users/$uid"
    test "$(as_uid "$uid" busybox id -u)" = "$uid"
    test "$(as_uid "$uid" busybox id -g)" = "$uid"
    as_uid "$uid" layout-switcher set history-persist true >/dev/null
    for db in diary history; do
        as_uid "$uid" layout-switcher "$db" enable >/dev/null
        echo "sample-$uid-$db" | as_uid "$uid" layout-switcher "$db" add >/dev/null
        as_uid "$uid" layout-switcher "$db" status | busybox grep -q '"entries":1'
    done
    test "$(as_uid "$uid" layout-switcher history get 1)" = "sample-$uid-history"
    for action in config doctor 'history status' 'diary status'; do
        as_uid "$uid" layout-switcher $action >/tmp/summary 2>/tmp/errors
        test ! -s /tmp/errors
        if busybox grep -q sample- /tmp/summary; then exit 1; fi
    done
    echo "UID $uid: own profile and summaries ok"
done
for uid in 1001 1002; do
    if test "$uid" = 1001; then other=1002; else other=1001; fi
    base=/users/$other
    records=$base/layout-switcher/records
    as_uid "$uid" busybox test -x "$base"
    for db in diary history; do
        for ext in bin key; do
            file="$records/$db.$ext"
            test -s "$file"
            test "$(busybox stat -c '%u:%a' "$file")" = "$other:600"
            if as_uid "$uid" busybox cat "$file" >/dev/null 2>/dev/null; then exit 1; fi
        done
        if as_uid "$uid" busybox env XDG_CONFIG_HOME="$base" layout-switcher "$db" status \
            >/tmp/stdout 2>/tmp/stderr; then exit 1; fi
        test ! -s /tmp/stdout
        test -s /tmp/stderr
        if busybox grep -q sample- /tmp/stderr; then exit 1; fi
        echo "UID $uid: $db of UID $other denied"
    done
done
for uid in 1001 1002; do
    test "$(as_uid "$uid" layout-switcher history get 1)" = "sample-$uid-history"
    for db in diary history; do
        as_uid "$uid" layout-switcher "$db" clear >/dev/null
        as_uid "$uid" layout-switcher "$db" status | busybox grep -q '"entries":0'
    done
done
echo "Owner access and cleanup ok"
"""


def image(root, binary):
    tree = root / "tree"
    for name in ("bin", "dev", "proc", "users", "tmp"):
        (tree / name).mkdir(parents=True)
    (tree / "bin/sh").symlink_to("busybox")
    (tree / "init").write_text(INIT)
    (tree / "init").chmod(0o755)
    (tree / "probe").write_text(PROBE)
    for name, source in [("layout-switcher", binary), ("setpriv", Path("/usr/bin/setpriv")),
                         ("busybox", Path("/bin/busybox"))]:
        shutil.copyfile(source, tree / "bin" / name).chmod(0o755)
        if name == "busybox":  # Mint ships a static busybox.
            continue
        deps = sp.check_output(["ldd", source], text=True, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
        for path in re.findall(r"(/[^\s]+) \(0x", deps):
            dest = tree / path.lstrip("/")
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, dest).chmod(0o755)
    archive = root / "initrd"
    for directory in (f for f in tree.rglob("*") if f.is_dir()):
        directory.chmod(0o755)
    files = sorted(str(f.relative_to(tree)) for f in tree.rglob("*"))
    with archive.open("xb") as out:
        sp.run(["cpio", "--quiet", "-o", "-H", "newc", "--owner=0:0"], cwd=tree,
               input="".join(f + "\n" for f in files).encode(), stdout=out, check=True)
    return archive


def check(binary, kernel):
    for path in (binary, kernel):
        with path.open("rb") as stream:
            print(path.name, hashlib.file_digest(stream, "sha256").hexdigest())
    with tempfile.TemporaryDirectory(prefix="layout-users-") as directory:
        root = Path(directory)
        initrd = image(root, binary)
        accelerator = "kvm" if os.access("/dev/kvm", os.R_OK | os.W_OK) else "tcg"
        run = sp.run(["qemu-system-x86_64", "-nodefaults", "-no-user-config", "-no-reboot",
                      "-accel", accelerator, "-cpu", "host" if accelerator == "kvm" else "max",
                      "-m", "768", "-nic", "none", "-display", "none", "-monitor", "none",
                      "-serial", "stdio", "-kernel", kernel, "-initrd", initrd,
                      "-append", "quiet console=ttyS0 panic=1 rdinit=/init"],
                     stdin=sp.DEVNULL, stdout=sp.PIPE, text=True, timeout=100, check=True)
        print(run.stdout.strip())
        if "USERS-PASS" not in run.stdout.splitlines():
            raise SystemExit("Проверка двух пользователей не пройдена")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("kernel", type=Path)
    args = parser.parse_args()
    check(args.binary.resolve(strict=True), args.kernel.resolve(strict=True))
