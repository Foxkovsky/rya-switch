"""Сверить таблицу команд с собранным приложением в пустом профиле без дисплея."""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import tempfile


def check(binary, profile):
    def cli(*args):
        env = {"HOME": profile, "XDG_CONFIG_HOME": profile, "PATH": "/usr/bin:/bin"}
        result = subprocess.run([binary, *args], env=env, cwd=profile, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=5)
        if result.returncode or result.stderr:
            raise RuntimeError(f"Ошибка команды {args[0]} — код {result.returncode}")
        return result.stdout.rstrip("\n")

    doc = (Path(__file__).resolve().parents[1] / "docs/settings.md").read_text()
    rows = [row for row in doc.splitlines() if row.startswith("| ")]
    counts = [0, 0]
    for line in cli("keys").splitlines():
        key, kind, label = line.split("\t")
        is_list = kind == "list"
        query = "list" if is_list else "get"
        matches = [row for row in rows if f"`{query} {key}`" in row]
        if len(matches) != 1 or label not in matches[0]:
            raise RuntimeError(f"Нет однозначной строки для {key}")
        # Only the documented operation on this key is allowed, with no shell.
        op = "put" if is_list else "set"
        examples = re.findall(rf"`({op} {re.escape(key)} [^`]+)`", matches[0])
        if not examples:
            raise RuntimeError(f"Нет примера для {key}")
        default = cli(query, key)
        if key == "diary-on-copy":
            cli("diary", "enable")
        for example in examples:
            args = shlex.split(example)
            cli(*args)
            changed = cli(query, key)
            if is_list:
                if json.loads(changed).get(args[2]) != args[3]:
                    raise RuntimeError(f"Не сохранилась запись {key}")
                if f"`remove {key} {args[2]}`" not in matches[0]:
                    raise RuntimeError(f"Нет команды удаления для {key}")
                cli("remove", key, args[2])
            else:
                if changed != args[2]:
                    raise RuntimeError(f"Не сохранился параметр {key}")
                cli("reset", key)
            if cli(query, key) != default:
                raise RuntimeError(f"Не восстановлено исходное значение {key}")
        if key == "diary-on-copy":
            cli("diary", "disable")
        counts[int(is_list)] += 1
    print(f"Проверено параметров — {counts[0]}, списков — {counts[1]}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path, help="Сборка layout-switcher")
    args = parser.parse_args()
    binary = args.binary.resolve()
    if not binary.is_file() or not os.access(binary, os.X_OK):
        parser.error("Нужен путь к исполняемому файлу")
    with tempfile.TemporaryDirectory(prefix="layout-settings-") as directory:
        check(binary, directory)
