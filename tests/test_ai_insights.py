import json
import runpy
import tempfile
import unittest
from pathlib import Path

api = runpy.run_path(str(Path(__file__).parents[1] / "scripts/ops/ai-insights.py"))


class InsightsTest(unittest.TestCase):
    def setUp(self):
        self.run_data = {
            "model": "gpt-6-luna",
            "commits": {"ref": "a" * 40, "skills-ref": "b" * 40},
            "samples": "1",
            "case": "a,b",
            "effort": "medium",
            "rows": [
                {
                    "id": "a",
                    "sample": 1,
                    "score": 1,
                    "seconds": 4,
                    "usage": {"input": 2, "output": 5, "cacheRead": 100},
                    "answer": "secret",
                },
                {
                    "id": "b",
                    "sample": 1,
                    "score": 0.4,
                    "seconds": 1,
                    "usage": {"input": 8, "output": 6},
                },
            ],
            "retries": [{"seconds": 2, "usage": {"input": 3, "output": 1}}],
        }

    def test_cost_includes_failures_and_retries(self):
        row = api["summarize"](self.run_data)
        self.assertEqual((row["tokens"], row["seconds"], row["score"]), (25, 7, 0.7))
        self.assertNotIn("secret", json.dumps(row))
        self.assertNotIn("unmatched", row["model"])
        self.run_data["rows"][0]["score"] = 0.3
        self.assertIsNone(api["summarize"](self.run_data)["seconds"])

    def test_missing_data_is_not_zero(self):
        self.run_data["rows"].pop()
        self.run_data["retries"] = [{}]
        row = api["summarize"](self.run_data)
        self.assertIsNone(row["tokens"])
        self.assertIn("unmatched", row["model"])

    def test_only_unresolved_checkpoints_are_counted(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            ledger = root / "tasks.json"
            task = {
                "status": "finished",
                "events": [{"kind": "failed-check", "text": "private"}],
                "reviews": [],
            }
            ledger.write_text(
                json.dumps(
                    {
                        "a": task,
                        "b": {
                            **task,
                            "events": [
                                *task["events"],
                                {"kind": "resolved", "items": ["event-1"]},
                            ],
                        },
                    }
                )
            )
            report = api["enrich"](
                {
                    "metrics": [
                        {"label": name}
                        for name in (
                            "Unresolved checks",
                            "Premature completion candidates",
                        )
                    ]
                },
                root,
                ledger,
            )
            self.assertEqual([m["value"] for m in report["metrics"][:2]], [1, 1])
            self.assertNotIn("private", json.dumps(report))

    def test_review_aggregates_remain_private(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            ledger = root / "tasks.json"
            ledger.write_text(
                json.dumps(
                    {
                        "private": {
                            "status": "finished",
                            "events": [],
                            "reviews": [
                                {"outcome": "false-positive", "evidence": "private"}
                            ],
                        }
                    }
                )
            )
            report = api["enrich"]({"metrics": []}, root, ledger)
            path = api["publish"](report, root)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("private", path.read_text())
            self.assertEqual(report["metrics"][-2]["value"], 1)
