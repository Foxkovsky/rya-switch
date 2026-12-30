"""Собрать локальный пакет RЯ Switch для Linux Mint x86-64 из конкретного коммита."""
import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess as sp
import sys
import tarfile
import tempfile
import tomllib


ROOT = Path(__file__).resolve().parents[1]
NAME = "layout-switcher"
PROGRAMS = (NAME, "liblayout_switcher.so")
DESKTOP = NAME + ".desktop"
ICONS = runpy.run_path(str(ROOT / "packaging/install.py"))["ICONS"]


def output(*args):
    return sp.check_output(args, cwd=ROOT, text=True, env=dict(os.environ, LC_ALL="C")).strip()


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def snapshot(source, commit):
    # Only the release inputs. Neither the worktree nor the test corpus is copied.
    archive = source.parent / "source.tar"
    # Older commits predate the application icon.
    icons = ["assets/icons/hicolor"] if output(
        "git", "ls-tree", "-d", commit, "--", "assets/icons/hicolor") else []
    sp.run(["git", "archive", "--format=tar", "--output", archive, commit, "--",
            "Cargo.toml", "Cargo.lock", "src", "data/" + DESKTOP, "packaging/install.py",
            "docs/install.md", *icons], cwd=ROOT, check=True)
    with tarfile.open(archive) as tar:
        if any(not (m.isfile() or m.isdir()) for m in tar):
            raise ValueError("Исходники содержат ссылки или специальные файлы")
        tar.extractall(source, filter="data")


def build(source, target, env):
    # Also remap dependencies' panic locations. Do not retain local paths in ELF.
    cargo_home = Path(os.environ.get("CARGO_HOME", Path.home() / ".cargo")).resolve()
    sysroot = output("rustc", "--print", "sysroot")
    flags = ["-Cstrip=symbols", f"--remap-path-prefix={cargo_home}=/cargo",
             f"--remap-path-prefix={sysroot}=/rust",
             f"--remap-path-prefix={source}=/src", f"--remap-path-prefix={target}=/target"]
    sp.run(["cargo", "build", "--release", "--locked", "--jobs=1", "--target-dir", target],
           cwd=source, check=True, env=dict(env, CARGO_ENCODED_RUSTFLAGS="\x1f".join(flags)))


def metadata(folder, version, commit, epoch):
    libraries = set()
    versions = []
    for program in PROGRAMS:
        binary = folder / program
        libraries.update(re.findall(r"\(NEEDED\).*?\[(.*?)\]", output("readelf", "-d", binary)))
        for version_id in re.findall(r"\bGLIBC_([0-9.]+)", output("readelf", "-V", binary)):
            versions.append(tuple(map(int, version_id.split("."))))
        if b"/home/" in binary.read_bytes() or os.fsencode(Path.home()) + b"/" in binary.read_bytes():
            raise ValueError(f"{program} содержит путь к домашней папке сборщика")
    if not versions or not libraries:
        raise ValueError("Не удалось определить зависимости ELF")
    format_id = 2 if (folder / "integrations").exists() else 1
    if (folder / "icons").exists():
        format_id = 3
    return {
        "package": NAME, "format": format_id, "version": version, "commit": commit,
        "commit_utc": dt.datetime.fromtimestamp(epoch, dt.timezone.utc).isoformat(),
        "compiler": output("rustc", "--version"), "target": "x86_64-unknown-linux-gnu",
        "glibc": ".".join(map(str, max(versions))), "libraries": sorted(libraries),
        "sha256": {str(p.relative_to(folder)): checksum(p) for p in sorted(folder.rglob("*")) if p.is_file()}
    }


def compress(folder, path, epoch):
    with path.open("xb") as file, gzip.GzipFile(
            filename="", fileobj=file, mode="wb", mtime=epoch) as gz, tarfile.open(
                fileobj=gz, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for item in sorted(folder.rglob("*")):
            if item.is_dir():
                continue
            info = tar.gettarinfo(str(item), arcname=str(item.relative_to(folder.parent)))
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            info.mtime = epoch
            info.mode = 0o755 if item.name in PROGRAMS else 0o644
            with item.open("rb") as stream:
                tar.addfile(info, stream)


def deb(folder, dest, info, env):
    # No maintainer scripts. A system package must never traverse users' homes.
    tree = folder.parent / "debian"
    lib = tree / "usr/lib" / NAME
    share = tree / "usr/share"
    doc = share / "doc" / NAME
    for path in [lib, tree / "usr/bin", share / "applications", doc, tree / "DEBIAN"]:
        path.mkdir(parents=True)
    tree.chmod(0o755)
    for name in PROGRAMS:
        shutil.copyfile(folder / name, lib / name).chmod(0o755)
    if (folder / "integrations").is_dir():
        shutil.copytree(folder / "integrations", lib / "integrations")
    if (folder / "icons").is_dir():
        shutil.copytree(folder / "icons", share / "icons")
    (tree / "usr/bin" / NAME).symlink_to("../lib/layout-switcher/layout-switcher")
    shutil.copyfile(folder / DESKTOP, share / "applications" / DESKTOP)
    for name in ("install.md", "build.json"):
        shutil.copyfile(folder / name, doc / name)
    version = info["version"] + "-0." + env["SOURCE_DATE_EPOCH"]
    # --ref can select a release before the rename. Use its desktop entry.
    brand = next(line.removeprefix("Name=") for line in (folder / DESKTOP).read_text().splitlines()
                 if line.startswith("Name="))
    (tree / "DEBIAN/control").write_text(f"""Package: {NAME}
Version: {version}
Architecture: amd64
Maintainer: {brand} <build@layout-switcher.invalid>
Homepage: https://github.com/Foxkovsky/rya-switch
Section: utils
Priority: optional
Depends: libc6 (>= {info['glibc']}), libgcc-s1, libgtk-3-0t64, libcairo2, libgdk-pixbuf-2.0-0, libglib2.0-0t64, libx11-6, libsodium23, glycin-loaders, libhunspell-1.7-0, hunspell-ru, hunspell-en-us, hicolor-icon-theme
Recommends: libgtk-layer-shell0, xdg-utils, libnotify-bin, sound-theme-freedesktop, pulseaudio-utils | pipewire-bin
Suggests: ibus, ibus-gtk3, ibus-gtk4, gir1.2-ibus-1.0, python3-gi
X-Git-Commit: {info['commit']}
Description: {brand} — Russian and English keyboard layout switcher with GTK 3 controls
""")
    for path in tree.rglob("*"):
        if not path.is_symlink() and path not in [lib / n for n in PROGRAMS]:
            path.chmod(0o755 if path.is_dir() else 0o644)
    sp.run(["dpkg-deb", "--root-owner-group", "--threads-max=1", "-Zxz", "-z6",
            "--build", tree, dest], check=True, env=env)


def package(out, ref, with_deb):
    if "host: x86_64-unknown-linux-gnu" not in output("rustc", "-vV").splitlines():
        raise ValueError("Для этого пакета нужен штатный Rust x86_64-unknown-linux-gnu")
    commit = output("git", "rev-parse", "--verify", "--end-of-options", ref + "^{commit}")
    epoch = int(output("git", "show", "-s", "--format=%ct", commit))
    env = dict(os.environ, SOURCE_DATE_EPOCH=str(epoch), LC_ALL="C.UTF-8", TZ="UTC")
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="layout-package-") as tmp:
        work = Path(tmp).resolve()
        source = work / "source"
        snapshot(source, commit)
        version = tomllib.loads((source / "Cargo.toml").read_text())["package"]["version"]
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
            raise ValueError("Ожидается числовая версия x.y.z")
        name = f"{NAME}-{version}-{commit[:12]}-linux-x86_64"
        folder = work / name
        folder.mkdir()
        target = Path(os.environ.get("CARGO_TARGET_DIR", work / "target")).resolve()
        build(source, target, env)
        for program in PROGRAMS:
            shutil.copyfile(target / "release" / program, folder / program).chmod(0o755)
        for path in ["packaging/install.py", "docs/install.md", "data/" + DESKTOP]:
            shutil.copyfile(source / path, folder / Path(path).name)
        if (source / "src/integrations").is_dir():
            shutil.copytree(source / "src/integrations", folder / "integrations")
        if f"Icon={NAME}" in (folder / DESKTOP).read_text().splitlines():
            for icon in ICONS:
                (folder / icon).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source / "assets" / icon, folder / icon)
        info = metadata(folder, version, commit, epoch)
        (folder / "build.json").write_text(json.dumps(info, indent=2, sort_keys=True) + "\n")
        files = [work / (name + ".tar.gz")]
        compress(folder, files[0], epoch)
        if with_deb:
            files.append(work / (name + ".deb"))
            deb(folder, files[-1], info, env)
        for path in files:
            line = f"{checksum(path)}  {path.name}\n"
            with (out / path.name).open("xb") as dst, path.open("rb") as src:
                shutil.copyfileobj(src, dst)
            with (out / (path.name + ".sha256")).open("x") as stream:
                stream.write(line)
            print(line, end="")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, required=True, help="Каталог пакетов")
    cli.add_argument("--ref", default="HEAD", help="Коммит или тег Git")
    cli.add_argument("--deb", action="store_true", help="Дополнительно собрать DEB для Mint 27")
    args = cli.parse_args()
    try:
        package(args.out.resolve(), args.ref, args.deb)
    except (OSError, ValueError, sp.SubprocessError, tarfile.TarError) as error:
        sys.exit(f"Сборка остановлена. {error}")
