"""Check the two local installers without executing them or contacting a network."""
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile


WIN = "a3928fd3924b4582dee1987170e3b5619e3473ed5241602bfe65040206d3a7c8"
MAC = "6d2d4ef247dc38feb626470624ee09f60798f76279728fd2cc0f1bc9ffb1be9e"


def check(path, expected):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    print(f"{path.name}  {path.stat().st_size} B  {sha.hexdigest()}", flush=True)
    if sha.hexdigest() != expected:
        raise ValueError(f"{path.name}: SHA-256 отличается от ТЗ. Проверьте источник и версию.")


def archive(*args):
    return subprocess.run(
        ["7z", *args], check=True, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, timeout=30
    ).stdout


def windows_version(path):
    listing = archive("l", str(path.resolve())).decode("utf-8", errors="replace")
    version = re.search(r"^ProductVersion:\s*([0-9.]+)\s*$", listing, re.MULTILINE)
    if not version or version[1] != "4.5.0.583":
        raise ValueError("Не подтверждена версия Windows в ProductVersion")
    return version[1]


def mac_version(path):
    with zipfile.ZipFile(path) as source, tempfile.TemporaryDirectory() as temp:
        pkg = Path(temp) / "installer.pkg"
        pkg.write_bytes(source.read("PuntoSwitcher Installer.pkg"))
        xml = archive("x", "-so", str(pkg), "ru.yandex.desktop.PuntoSwitcher.PS.pkg/PackageInfo")
    info = ET.fromstring(xml)
    bundle = info.find("./bundle[@id='ru.yandex.desktop.PuntoSwitcher']")
    if bundle is None:
        raise ValueError("Не найден основной пакет macOS")
    version = bundle.get("CFBundleShortVersionString")
    build = bundle.get("CFBundleVersion")
    if (version, build) != ("2.1.5", "1724"):
        raise ValueError(f"Другая версия macOS: {version} ({build})")
    return f"{version} ({build})"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("windows", type=Path)
    parser.add_argument("macos", type=Path)
    args = parser.parse_args()
    try:
        # Only parse metadata after both downloaded files match the pinned digests.
        check(args.windows, WIN)
        check(args.macos, MAC)
        print("Windows", windows_version(args.windows))
        print("macOS", mac_version(args.macos))
    except (OSError, ValueError, subprocess.SubprocessError, zipfile.BadZipFile,
            KeyError, ET.ParseError) as error:
        print(f"Проверка прервана: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
