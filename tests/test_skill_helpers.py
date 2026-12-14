"""Offline smoke tests for the packaged skill's deterministic helpers."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "legal-proof" / "scripts"


class SkillHelpersTest(unittest.TestCase):
    def invoke(self, script, *args):
        return subprocess.run(
            [sys.executable, str(SCRIPTS / script), *map(str, args)],
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=False,
        )

    def test_logic_detects_and_resolves_boundary_overlap(self):
        model = {
            "domain": {"x": [9999, 10000, 10001], "waived": [False, True]},
            "assume": ["x >= 0"],
            "rules": {
                "low": "not waived and x <= 10000",
                "high": "not waived and x >= 10000",
            },
            "checks": {
                "no_overlap": "not (low and high)",
                "no_gap": "waived or low or high",
            },
        }
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "model.json"
            path.write_text(json.dumps(model), encoding="utf-8")
            result = self.invoke("logic.py", path)
            self.assertEqual(result.returncode, 1, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["admissible"], 6)
            self.assertEqual(report["checks"]["no_overlap"]["failures"], 1)
            example = report["checks"]["no_overlap"]["first_counterexample"]
            self.assertEqual((example["x"], example["waived"]), (10000, False))

            model["rules"]["high"] = "not waived and x > 10000"
            path.write_text(json.dumps(model), encoding="utf-8")
            corrected = self.invoke("logic.py", path)
            self.assertEqual(corrected.returncode, 0, corrected.stderr)
            checks = json.loads(corrected.stdout)["checks"]
            self.assertEqual(checks["no_overlap"]["failures"], 0)
            self.assertEqual(checks["no_gap"]["failures"], 0)

    def test_quotation_checks_respect_page(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            document = root / "source.txt"
            document.write_text("Первый текст.\fОплата после приёмки.", encoding="utf-8")
            quotes = root / "quotes.json"
            quotes.write_text(
                json.dumps([
                    {"id": "match", "quote": "Оплата после приёмки.", "page": 2},
                    {"id": "wrong", "quote": "Оплата после приёмки.", "page": 1},
                ], ensure_ascii=False),
                encoding="utf-8",
            )
            result = self.invoke("check_text.py", document, "--quotes", quotes)
            self.assertEqual(result.returncode, 1, result.stderr)
            matches = {entry["id"]: entry["status"] for entry in json.loads(result.stdout)["quotes"]}
            self.assertEqual(matches, {"match": "matched", "wrong": "wrong_page"})


if __name__ == "__main__":
    unittest.main()
