"""Rebuild or verify the hicolor PNGs and the self-contained README cover from one SVG."""
import argparse
from pathlib import Path
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "assets/icons/hicolor"
SIZES = (16, 22, 24, 32, 48, 64, 128, 256, 512)
LOGO = ICONS / "scalable/apps/layout-switcher.svg"
COVER = ROOT / "assets/cover.svg"


def cover(svg):
    # GitHub renders an SVG as an image. It cannot load external references.
    start, end = "<!-- logo:start -->", "<!-- logo:end -->"
    before, middle = COVER.read_text().split(start)
    _, after = middle.split(end)
    logo = svg[svg.index("<defs>"):svg.rindex("</svg>")].strip()
    if ET.fromstring(svg).get("viewBox") != "0 0 512 512":
        raise ValueError("Unexpected viewBox")
    result = (before + start + '\n    <g id="logo" transform="translate(78 47) scale(.15625)">\n'
              + logo + "\n    </g>\n    " + end + after)
    ids = [node.get("id") for node in ET.fromstring(result).iter() if node.get("id")]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate SVG id")
    return result.encode()


def resources():
    svg = LOGO.read_bytes()
    yield COVER, cover(svg.decode())
    for side in SIZES:
        png = subprocess.check_output(
            ["inkscape", "--pipe", "--export-type=png", "--export-filename=-",
             f"--export-width={side}", f"--export-height={side}"], input=svg)
        if not png.startswith(b"\x89PNG\r\n\x1a\n") or png[24:26] != bytes([8, 6]):
            raise ValueError("Expected 8-bit RGBA")
        yield ICONS / f"{side}x{side}/apps/layout-switcher.png", png


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Compare without writing")
    args = parser.parse_args()
    failed = False
    for target, data in resources():
        if target.resolve() != target or target.is_symlink():
            raise ValueError(f"Refusing a symbolic link: {target}")
        if target.is_file() and target.read_bytes() == data:
            continue
        if args.check:
            failed = True
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
                pending = Path(tmp) / target.name
                pending.write_bytes(data)
                pending.replace(target)
        print(target.relative_to(ROOT))
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
