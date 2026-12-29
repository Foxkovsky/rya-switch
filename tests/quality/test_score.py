"""Contract tests with artificial observations. Never replay the acceptance set."""

from contextlib import redirect_stdout
import hashlib
import io
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

import score


def example(i, wrong, start="EN"):
    word = "ghbdtn" if wrong else "her"
    return score.Case(
        str(i),
        "word",
        start,
        "Test: ",
        word,
        "привет" if wrong else word,
        "RU" if wrong else start,
    )


def result(case, text=None, layout=None, action=False):
    return {
        "id": case.id,
        "text": case.original if text is None else text,
        "layout": layout or case.layout,
        "intervened": action,
    }


class Datasets(unittest.TestCase):
    """Use artificial rows for 2.0. No access to its acceptance examples."""

    @classmethod
    def setUpClass(cls):
        cls.dev = score.load("dev")
        cls.original = score.load("holdout")
        cls.synthetic = [
            row._replace(id="sample-" + row.id, typed="sample-" + row.typed,
                         expected="sample-" + row.expected)
            for row in cls.original
        ]

    def test_versions_and_profiles(self):
        self.assertEqual(score.VERSIONS, {"dev": "1.0", "holdout": "1.0", "holdout-2": "2.0"})
        self.assertEqual(score.VERSIONS.keys(), score.DIGESTS.keys())
        self.assertEqual(len(self.dev), 192)
        self.assertEqual(len(self.original), 768)
        score.validate("holdout-2", self.synthetic)
        # A category count can drift even if totals and number of errors match.
        bad = self.synthetic.copy()
        index = next(i for i, row in enumerate(bad) if row.category == "short")
        bad[index] = bad[index]._replace(category="word")
        for rows in (self.dev, self.synthetic[:-1], bad):
            with self.assertRaisesRegex(ValueError, "распределение"):
                score.validate("holdout-2", rows)

    def test_separation_checks_id_input_target_and_cross_role_reuse(self):
        def verify(rows):
            fixtures = {"dev": self.dev, "holdout": self.original, "holdout-2": rows}
            with patch.object(score, "load", side_effect=fixtures.__getitem__):
                with redirect_stdout(io.StringIO()):
                    score.check()

        verify(self.synthetic)
        for previous in (self.dev, self.original):
            old = next(row for row in previous if row.error)
            for field, value in (("id", old.id), ("typed", old.typed),
                                 ("expected", old.expected), ("typed", old.expected)):
                rows = self.synthetic.copy()
                rows[0] = rows[0]._replace(**{field: value.upper()})
                with self.assertRaisesRegex(ValueError, "пересекается"):
                    verify(rows)

    def test_version_two_scoring_and_digest(self):
        raw = ("\n".join("\t".join(row) for row in [score.Case._fields, *self.synthetic]) + "\n").encode()
        digest = hashlib.sha256(raw).hexdigest()
        answers = "\n".join(json.dumps(result(c, c.target, c.next_layout, c.error))
                            for c in self.synthetic)
        output = io.StringIO()
        with patch.dict(score.DIGESTS, {"holdout-2": digest}):
            with patch.object(score.Path, "read_bytes", return_value=raw + b"\n"):
                with self.assertRaisesRegex(ValueError, r"версии 2\.0"):
                    score.load("holdout-2")
            with patch.object(score.Path, "read_bytes", return_value=raw), \
                    patch.object(sys, "argv", ["score.py", "score", "holdout-2"]), \
                    patch.object(sys, "stdin", io.StringIO(answers)), redirect_stdout(output):
                self.assertEqual(score.main(), 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["version"], "2.0")
        self.assertEqual(report["split"], "holdout-2")
        self.assertEqual(report["sha256"], digest)
        for direction in ("EN→RU", "RU→EN"):
            part = report[direction]
            self.assertEqual(part["false_rate"]["fraction"], "0/256")
            self.assertEqual(part["precision"]["fraction"], "128/128")
            self.assertEqual(part["recall"]["fraction"], "128/128")
            self.assertEqual(part["false_rate"]["threshold"], "≤0%")
            self.assertEqual(part["precision"]["threshold"], "≥99%")
            self.assertEqual(part["recall"]["threshold"], "≥75%")


class Evaluation(unittest.TestCase):
    def test_manual_example(self):
        cases = [example(i, i >= 4) for i in range(8)]
        answers = [result(row) for row in cases]
        answers[0]["layout"] = "RU"
        answers[4] = result(cases[4], "Test: привет ", "RU", True)
        answers[5] = result(cases[5], "Test: привет ", "RU", True)
        answers[6] = result(cases[6], "Test: привет ", "EN", True)
        report = score.measure(cases, {r["id"]: r for r in answers})
        self.assertEqual(
            report["counts"],
            dict(correct=4, errors=4, interventions=4, false_interventions=1, fixed=2),
        )
        self.assertEqual(report["false_rate"]["fraction"], "1/4")
        self.assertEqual(report["precision"]["fraction"], "2/4")
        self.assertEqual(report["recall"]["fraction"], "2/4")
        self.assertEqual(report["misses"], ["0", "6", "7"])
        self.assertEqual(report["categories"], {"word": {"total": 8, "missed": 3}})
        self.assertFalse(report["passed"])

    def test_no_intervention_fails(self):
        cases = [example(1, False), example(2, True)]
        report = score.measure(cases, {row.id: result(row) for row in cases})
        self.assertEqual(report["false_rate"]["percent"], 0)
        self.assertIsNone(report["precision"]["percent"])
        self.assertFalse(report["precision"]["passed"])
        self.assertEqual(report["recall"]["percent"], 0)
        self.assertFalse(report["passed"])

    def test_empty_denominators(self):
        report = score.measure([], {})
        for key in ("false_rate", "precision", "recall"):
            self.assertIsNone(report[key]["percent"])
            self.assertFalse(report[key]["passed"])
        self.assertFalse(report["passed"])

    def test_intervention_even_if_reverted(self):
        c = example(0, False)
        report = score.measure([c], {c.id: result(c, action=True)})
        self.assertEqual(report["counts"]["false_interventions"], 1)
        self.assertEqual(report["misses"], [c.id])

    def test_no_partial_credit(self):
        c = example(0, True)
        for text, layout in [
            ("Test: привет ", "EN"),
            ("Test: ghbdtn ", "RU"),
            ("привет ", "RU"),
            ("Test: привет", "RU"),
        ]:
            with self.subTest(text=text, layout=layout):
                report = score.measure([c], {c.id: result(c, text, layout, True)})
                self.assertEqual(report["counts"]["fixed"], 0)
                self.assertEqual(report["counts"]["interventions"], 1)

    def test_thresholds_use_exact_ratios(self):
        self.assertTrue(score.metrics(256, 128, 96, 0, 96)["passed"])
        self.assertFalse(score.metrics(256, 128, 95, 0, 95)["passed"])
        self.assertTrue(score.metrics(256, 128, 100, 0, 99)["passed"])
        self.assertFalse(score.metrics(256, 128, 99, 0, 98)["passed"])
        self.assertFalse(score.metrics(256, 128, 101, 1, 100)["passed"])

    def test_no_answers_in_export(self):
        c = example(1, True)
        self.assertEqual(
            c.stimulus(),
            {"id": "1", "prefix": "Test: ", "layout": "EN", "typed": "ghbdtn "},
        )

    def test_strict_result_set(self):
        c = example(0, True)
        a = result(c)
        good = json.dumps(a)
        self.assertEqual(score.read_answers(io.StringIO(good), [c]), {c.id: a})
        for raw in [
            "",
            good + "\n" + good,
            "{}",
            "[]",
            "broken",
            json.dumps(dict(a, layout="ru")),
            json.dumps(dict(a, id="unknown")),
            json.dumps(dict(a, text=42)),
            json.dumps(dict(a, intervened=0)),
        ]:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    score.read_answers(io.StringIO(raw), [c])

    def test_cli_status_codes(self):
        command = [sys.executable, "-B", score.__file__]
        cases = score.load("dev")
        tasks = subprocess.check_output([*command, "export", "dev"], text=True)
        self.assertEqual(
            [json.loads(r) for r in tasks.splitlines()], [c.stimulus() for c in cases]
        )
        perfect = [result(c, c.target, c.next_layout, c.error) for c in cases]
        inactive = [result(c) for c in cases]
        for status, rows in [(0, perfect), (1, inactive), (2, inactive[:-1])]:
            with self.subTest(status=status):
                run = subprocess.run(
                    [*command, "score", "dev"],
                    text=True,
                    capture_output=True,
                    timeout=10,
                    input="\n".join(map(json.dumps, rows)),
                )
                self.assertEqual(run.returncode, status, run.stderr)
                if status < 2:
                    report = json.loads(run.stdout)
                    self.assertEqual(report["version"], "1.0")
                    self.assertEqual(report["passed"], status == 0)
                    self.assertEqual(len(report["RU→EN"]["categories"]), 11)
                else:
                    self.assertEqual(run.stdout, "")

    def test_each_direction_must_pass(self):
        cases = score.load("dev")
        answers = {c.id: result(c, c.target, c.next_layout, c.error) for c in cases}
        self.assertTrue(score.evaluate(cases, answers)["passed"])
        for c in cases:
            if c.layout == "RU":
                answers[c.id] = result(c)
        report = score.evaluate(cases, answers)
        self.assertTrue(report["EN→RU"]["passed"])
        self.assertFalse(report["RU→EN"]["passed"])
        self.assertFalse(report["passed"])


if __name__ == "__main__":
    unittest.main()
