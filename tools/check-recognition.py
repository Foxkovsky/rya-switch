"""Проверить решения установленной или собранной программы только на dev.tsv."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile


SCORER = Path(__file__).resolve().parents[1] / "tests" / "quality" / "score.py"
RULES = "hunspell-pair-2"


def run(binary, profile):
    env = {"HOME": profile, "XDG_CONFIG_HOME": profile, "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}

    def cli(*args, data=""):
        result = subprocess.run(
            [binary, *args], input=data, capture_output=True, encoding="utf-8",
            cwd=profile, env=env, timeout=30,
        )
        if result.returncode or result.stderr:
            raise RuntimeError(f"Ошибка {args[0]} — код {result.returncode}. {result.stderr.strip()}")
        return result.stdout

    version = cli("--version").strip()
    options = {k: cli("get", k).strip() for k in ("auto", "learning", "layout-en", "layout-ru")}
    if options != {"auto": "true", "learning": "false", "layout-en": "us", "layout-ru": "ru"}:
        raise RuntimeError("В чистом профиле изменились параметры проверки")
    for name in ("rules", "expansions"):
        if json.loads(cli("list", name)) != {}:
            raise RuntimeError("Для измерения нужен профиль без пользовательских правил")

    # Keep labels and categories out of the recognizer. Collect all predictions
    # before passing them to the unchanged, versioned reference scorer.
    scorer = [sys.executable, "-B", SCORER]
    stimuli = subprocess.check_output([*scorer, "export", "dev"], encoding="utf-8")
    answers = cli("decide", "--batch", data=stimuli)
    score = subprocess.run(
        [*scorer, "score", "dev"], input=answers, stdout=subprocess.PIPE, encoding="utf-8"
    )
    if score.returncode not in (0, 1):
        raise RuntimeError("Ошибка формата данных или неполный прогон")
    hashes = {}
    for locale in ("en_US", "ru_RU"):
        for suffix in ("aff", "dic"):
            path = Path("/usr/share/hunspell") / f"{locale}.{suffix}"
            hashes[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()

    return {
        "build": version,
        "rules": RULES,
        "profile": options,
        "dictionaries_sha256": hashes,
        **json.loads(score.stdout),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path, help="Путь к layout-switcher")
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory(prefix="layout-recognition-") as directory:
            report = run(args.binary.resolve(), directory)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        parser.error(str(error))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
