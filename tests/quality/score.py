"""Measure automatic correction on frozen test data. No recognizer or input hooks."""

import argparse
import csv
import hashlib
import io
import json
import sys
from collections import Counter
from pathlib import Path
from typing import NamedTuple

VERSIONS = {"dev": "1.0", "holdout": "1.0", "holdout-2": "2.0"}
DIGESTS = {
    "dev": "0214db34ca08f6b03a63aa896509720d4839e2333d59057434befe9168f9d1b6",
    "holdout": "f34338127c94ecc7bc1d0e19585a2b69f06ce21c94057afad6cbbd7d1d7aef19",
    "holdout-2": "4a985b1ae1ad7b5bc69bde1e9a493e83302544b41a27a335397b11e447e4cdcf",
}
DIRECTIONS = {"EN": "RU", "RU": "EN"}
# Correct / incorrect inputs per direction in docs/quality.md. Both acceptance
# sets have four times the development counts, with exactly the same gates.
CATEGORIES = {
    "word": (24, 24),
    "short": (4, 2),
    "ambiguous": (1, 0),
    "name": (6, 3),
    "mixed": (4, 3),
    "code": (4, 0),
    "command": (4, 0),
    "email": (4, 0),
    "url": (4, 0),
    "number": (4, 0),
    "punctuation": (5, 0),
}


class Case(NamedTuple):
    id: str
    category: str
    layout: str
    prefix: str
    typed: str
    expected: str
    next_layout: str

    @property
    def error(self):
        return self.layout != self.next_layout

    @property
    def original(self):
        return self.prefix + self.typed + " "

    @property
    def target(self):
        return self.prefix + self.expected + " "

    def stimulus(self):
        return {
            "id": self.id,
            "layout": self.layout,
            "prefix": self.prefix,
            "typed": self.typed + " ",
        }


def load(split):
    raw = Path(__file__).with_name(split + ".tsv").read_bytes()
    if hashlib.sha256(raw).hexdigest() != DIGESTS[split]:
        raise ValueError(f"{split}.tsv не соответствует версии {VERSIONS[split]}")
    reader = csv.reader(
        io.StringIO(raw.decode("utf-8")), delimiter="\t", quoting=csv.QUOTE_NONE
    )
    if tuple(next(reader, ())) != Case._fields:
        raise ValueError("Неверный заголовок TSV")
    try:
        rows = [Case(*row) for row in reader]
    except TypeError as exc:
        raise ValueError("Неверное количество столбцов TSV") from exc
    validate(split, rows)
    return rows


def validate(split, rows):
    for row in rows:
        if (
            not row.id
            or row.layout not in DIRECTIONS
            or row.next_layout not in DIRECTIONS
            or row.error != (row.typed != row.expected)
            or not row.typed
            or not row.expected
        ):
            raise ValueError(f"Противоречивая разметка {row.id}")
    scale = 1 if split == "dev" else 4
    expected = {
        (category, wrong): count * scale
        for category, counts in CATEGORIES.items()
        for wrong, count in zip((False, True), counts)
        if count
    }
    for source in DIRECTIONS:
        actual = Counter((r.category, r.error) for r in rows if r.layout == source)
        if actual != expected:
            raise ValueError(f"Неверное распределение примеров {split} для {source}")
    for field in ("id", "typed", "expected"):
        if len({getattr(r, field).casefold() for r in rows}) != len(rows):
            raise ValueError(f"Повторы в поле {field} набора {split}")


def check():
    seen_ids, seen_tokens = set(), set()
    for split, digest in DIGESTS.items():
        rows = load(split)
        ids = {r.id.casefold() for r in rows}
        # A previous target must not reappear as an input in a later split.
        tokens = {word.casefold() for r in rows for word in (r.typed, r.expected)}
        if seen_ids & ids or seen_tokens & tokens:
            raise ValueError(f"Набор {split} пересекается с предыдущими по ID или словам")
        seen_ids.update(ids)
        seen_tokens.update(tokens)
        print(f"{split} {VERSIONS[split]}: {len(rows)} — SHA-256 {digest}")
    print("Все наборы проверены. Пересечений по ID, вводу и целевым токенам нет.")


def read_answers(stream, cases):
    missing = {c.id for c in cases}
    answers = {}
    for number, line in enumerate(stream, 1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            raise ValueError(f"Строка {number} не содержит корректный JSON") from None
        if (
            not isinstance(row, dict)
            or set(row) != {"id", "text", "layout", "intervened"}
            or not isinstance(row["text"], str)
            or not isinstance(row["id"], str)
            or not isinstance(row["intervened"], bool)
            or row["layout"] not in ("EN", "RU")
            or row["id"] not in missing
        ):
            raise ValueError(f"Строка {number} содержит неверные поля, повтор или чужой ID")
        missing.remove(row["id"])
        answers[row["id"]] = row
    if missing:
        raise ValueError(f"Нет наблюдений для {len(missing)} строк")
    return answers


def ratio(n, d, threshold, upper=False):
    # Compare exact integers. Display rounding must not affect the verdict.
    test = n * 100 <= threshold * d if upper else n * 100 >= threshold * d
    return {
        "fraction": f"{n}/{d}",
        "percent": round(100 * n / d, 4) if d else None,
        "threshold": ("≤" if upper else "≥") + f"{threshold}%",
        "passed": d > 0 and test,
    }


def metrics(correct, errors, interventions, false_interventions, fixed):
    rates = {
        "false_rate": ratio(false_interventions, correct, 0, upper=True),
        "precision": ratio(fixed, interventions, 99),
        "recall": ratio(fixed, errors, 75),
    }
    return {**rates, "passed": all(item["passed"] for item in rates.values())}


def measure(cases, answers):
    errors = interventions = false_interventions = fixed = 0
    misses = []
    miss_categories = Counter()
    for case in cases:
        row = answers[case.id]
        actual = (row["text"], row["layout"])
        acted = row["intervened"] or actual != (case.original, case.layout)
        success = case.error and actual == (case.target, case.next_layout)
        errors += case.error
        interventions += acted
        false_interventions += acted and not case.error
        fixed += success
        if (case.error and not success) or (not case.error and acted):
            misses.append(case.id)
            miss_categories[case.category] += 1
    counts = dict(
        correct=len(cases) - errors,
        errors=errors,
        interventions=interventions,
        false_interventions=false_interventions,
        fixed=fixed,
    )
    totals = Counter(case.category for case in cases)
    breakdown = {
        cat: {"total": totals[cat], "missed": miss_categories[cat]}
        for cat in sorted(totals)
    }
    return {
        "counts": counts,
        **metrics(**counts),
        "categories": breakdown,
        "misses": misses,
    }


def evaluate(cases, answers):
    directions = {
        f"{source}→{target}": measure([r for r in cases if r.layout == source], answers)
        for source, target in DIRECTIONS.items()
    }
    return {**directions, "passed": all(d["passed"] for d in directions.values())}


def main():
    parser = argparse.ArgumentParser(description="Проверка качества RU ↔ EN")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="проверить версии и состав наборов")
    for action, help_text in [
        ("export", "вывести задания без ответов в JSONL"),
        ("score", "прочитать наблюдения JSONL из stdin"),
    ]:
        cmd = commands.add_parser(action, help=help_text)
        cmd.add_argument("split", choices=DIGESTS)
    args = parser.parse_args()
    try:
        if args.command == "check":
            check()
            return 0
        cases = load(args.split)
        if args.command == "export":
            for case in cases:
                print(json.dumps(case.stimulus(), ensure_ascii=False))
            return 0
        answers = read_answers(sys.stdin, cases)
        report = evaluate(cases, answers)
        print(
            json.dumps(
                {
                    "version": VERSIONS[args.split],
                    "split": args.split,
                    "sha256": DIGESTS[args.split],
                    **report,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if report["passed"] else 1
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
