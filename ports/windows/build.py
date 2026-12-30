"""Build the standalone Win32 preview with Rust and MinGW-w64."""
import argparse
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
PORTS = HERE.parent
ROOT = PORTS.parent
TARGET = "x86_64-pc-windows-gnu"


def icon(path):
    # Vista and later accept PNG data inside ICO. Reuse the approved exports.
    sizes = (16, 24, 32, 48, 64, 128, 256)
    blobs = bytearray()
    directory = bytearray(struct.pack("<HHH", 0, 1, len(sizes)))
    for size in sizes:
        image = ROOT / f"assets/icons/hicolor/{size}x{size}/apps/layout-switcher.png"
        png = image.read_bytes()
        if struct.unpack(">II", png[16:24]) != (size, size):
            raise ValueError(f"Wrong icon size in {image}")
        directory += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32,
                                 len(png), 6 + 16 * len(sizes) + len(blobs))
        blobs += png
    path.write_bytes(directory + blobs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--sysroot", type=Path, help="Optional isolated Rust sysroot")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(exist_ok=True, parents=True)
    prefix = "" if os.name == "nt" else "x86_64-w64-mingw32-"
    cc = os.environ.get("CC", prefix + "gcc")
    windres = os.environ.get("WINDRES", prefix + "windres")
    sysroot = ["--sysroot", args.sysroot.resolve()] if args.sysroot else []

    with tempfile.TemporaryDirectory(dir=out) as tmp:
        def run(*cmd):
            subprocess.run(cmd, cwd=tmp, check=True)

        run("rustc", "--edition", "2024", "--target", TARGET, *sysroot,
            "--crate-name", "rya", "--crate-type", "staticlib", "-O", "-C", "panic=abort",
            "--remap-path-prefix", f"{ROOT}=/rya", PORTS / "lib.rs", "-o", "librya.a")
        icon(Path(tmp) / "rya.ico")
        (Path(tmp) / "rya.manifest").write_bytes((HERE / "app.manifest").read_bytes())
        (Path(tmp) / "rya.rc").write_text('101 ICON "rya.ico"\n1 24 "rya.manifest"\n', encoding="ascii")
        run(windres, "--preprocessor", cc, "--preprocessor-arg=-E", "--preprocessor-arg=-xc",
            "-i", "rya.rc", "-O", "coff", "-o", "rya.o")
        flags = ["-std=c11", "-Wall", "-Wextra", "-Werror", "-finput-charset=UTF-8",
                 "-Os", "-s", "-static", "-I", PORTS]
        # Some MinGW-w64 versions expose Rust std's WaitOnAddress and
        # WakeByAddress* imports only through the synchronization library.
        libs = ["librya.a", "-lkernel32", "-lntdll", "-luserenv", "-lws2_32", "-ldbghelp",
                "-lbcrypt", "-ladvapi32", "-lsynchronization"]
        run(cc, *flags, "-shared", HERE / "service.c", HERE / "profiles.c",
            HERE / "edit.c", "rya.o", *libs,
            "-luser32", "-lole32", "-loleaut32", "-luuid", "-lcomctl32", "-ladvapi32", "-o", out / "rya-tsf.dll")
        run(cc, *flags, PORTS / "check.c", *libs, "-o", out / "check.exe")
        run(cc, *flags, "-municode", HERE / "test-service.c", "-lole32", "-luuid", "-o", out / "test-service.exe")
        run(cc, *flags, "-municode", HERE / "test-words.c", HERE / "spell.c", *libs,
            "-lole32", "-luuid", "-o", out / "test-words.exe")
        adapter = [HERE / "auto.c", HERE / "spell.c", *libs, "-luser32", "-lgdi32", "-lole32", "-luuid"]
        run(cc, *flags, "-municode", HERE / "test-fields.c", *adapter, "-o", out / "test-fields.exe")
        run(cc, *flags, "-mwindows", "-municode", HERE / "main.c", HERE / "profiles.c", "rya.o", *adapter,
            "-o", out / "rya-switch.exe")
        run(cc, *flags, "-municode", HERE / "web.c", "rya.o", *adapter,
            "-o", out / "rya-browser.exe")
    shutil.copyfile(HERE / "install-browser.ps1", out / "install-browser.ps1")
    extension = out / "browser"
    extension.mkdir(exist_ok=True)
    for name in ("worker.js", "content.js"):
        shutil.copyfile(HERE / "browser" / name, extension / name)
    manifest = json.loads((HERE / "browser/manifest.json").read_text(encoding="utf-8"))
    icons = {}
    for size in (16, 24, 32, 48, 128):
        name = f"rya-{size}.png"
        shutil.copyfile(ROOT / f"assets/icons/hicolor/{size}x{size}/apps/layout-switcher.png",
                        extension / name)
        icons[str(size)] = name
    manifest["icons"] = icons
    manifest["action"]["default_icon"] = icons
    (extension / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
