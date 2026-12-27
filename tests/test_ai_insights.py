import json
import runpy
import tempfile
import unittest
from datetime import datetime, timezone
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
                        "legacy": {
                            "status": "finished",
                            "requirements": ["private acceptance criterion"],
                            "events": [
                                {"kind": "pending", "text": "private old progress"},
                                {"kind": "done", "text": "private legacy evidence"},
                            ],
                            "reviews": [],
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

    def test_weekly_report_uses_recent_evidence_and_testable_proposals(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for name, date in (("current", "2026-12-23"), ("older", "2026-12-15")):
                directory = root / name
                directory.mkdir()
                (directory / "results.json").write_text(
                    json.dumps(
                        self.run_data
                        | {
                            "at": date + "T10:00:00Z",
                            "comparison": {
                                "baseline": "private",
                                "alerts": ["private"],
                            },
                        }
                    )
                )
            ledger = root / "tasks.json"
            ledger.write_text(
                json.dumps(
                    {
                        "private": {
                            "status": "finished",
                            "events": [],
                            "reviews": [
                                {
                                    "outcome": "false-positive",
                                    "at": "2026-12-23T09:00:00Z",
                                },
                                {"outcome": "accepted", "at": "2026-12-15T09:00:00Z"},
                            ],
                        }
                    }
                )
            )
            now = datetime(2026, 12, 26, tzinfo=timezone.utc)
            errors = {"usage_limit": {"events": 2, "runs": 2}}
            history = {
                "byMode": {},
                "byModel": [],
                "continuationNudges": 3,
                "attributedNudges": 2,
                "errors": errors,
            }
            report = api["enrich"](
                {
                    "metrics": [],
                    "days": 7,
                    "generatedAt": now.isoformat(),
                    "history": {"current": history, "prior": history},
                },
                root,
                ledger,
                now,
            )
            report["proposals"] = api["proposals"](report)
            self.assertEqual(
                report["recentBenchmarks"], {"comparisons": 1, "alerts": 1}
            )
            self.assertEqual(
                report["recentReviews"],
                {"accepted": 0, "rejected": 0, "false-positive": 1},
            )
            self.assertEqual(len(report["proposals"]), 3)
            self.assertIn("same baseline", report["proposals"][0]["trial"])
            self.assertIn("nudges per 100", report["proposals"][1]["check"])
            self.assertIn("headroom", report["proposals"][2]["trial"])
            target = api["publish"](report, root)
            self.assertNotIn("private", target.read_text())
            text = root / "insights.txt"
            self.assertEqual(text.stat().st_mode & 0o777, 0o600)
            self.assertNotIn("secret", text.read_text())
            self.assertIn("1 false-positive", text.read_text())
            self.assertIn("1 across 1 matched comparisons", text.read_text())

    def test_missing_recent_evidence_does_not_trigger_a_proposal(self):
        self.assertEqual(
            api["proposals"](
                {
                    "metrics": [],
                    "recentBenchmarks": {"comparisons": 0, "alerts": None},
                    "recentReviews": {"false-positive": 0},
                }
            ),
            [],
        )
