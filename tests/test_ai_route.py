import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

SCRIPT = Path(
    os.environ.get("AI_ROUTE", Path(__file__).parents[1] / "scripts/ops/ai-route.py")
)
SPEC = importlib.util.spec_from_file_location("ai_route", SCRIPT)
route = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(route)


class RouteTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.database = self.root / "broxy.db"
        self.now = 10_000_000
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("""
                CREATE TABLE quota(
                  time_ms INTEGER, provider TEXT, account TEXT, kind TEXT,
                  used_percent REAL, resets_ms INTEGER
                )
            """)

    def test_quota_pairs_windows_per_account_and_keeps_freshest_value(self):
        now = self.now
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executemany(
                "INSERT INTO quota VALUES (?,?,?,?,?,?)",
                [
                    (now - 1, "codex", "low", "5h", 44, now + 500),
                    (now, "codex", "low", "5h", 78, now + 500),
                    (now, "codex", "low", "7d", 87, now + 500),
                    (now, "codex", "best", "5h", 20, now + 500),
                    (now, "codex", "best", "7d", 33, now + 500),
                    (now, "codex", "partial", "5h", 1, now + 500),
                    (now, "claude", "first", "5h", 1, now + 500),
                    (now, "claude", "second", "7d", 1, now + 500),
                ],
            )
        self.assertEqual(route.quota_snapshot(self.database, now), {"codex": 67})
        self.assertEqual(route.quota_snapshot(self.database, now + 501), {})
        self.assertEqual(
            route.quota_snapshot(self.database, now + route.QUOTA_MAX_AGE_MS + 1), {}
        )

    def test_exhausted_account_does_not_conflate_stale_others(self):
        now = self.now
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executemany(
                "INSERT INTO quota VALUES (?,?,?,?,?,?)",
                [
                    (now, "codex", "full", "5h", 100, now + 500),
                    (now, "codex", "full", "7d", 80, now + 500),
                    (
                        now - route.QUOTA_MAX_AGE_MS - 1,
                        "claude",
                        "old",
                        "5h",
                        4,
                        now + 500,
                    ),
                    (now, "claude", "full", "5h", 100, now + 500),
                    (now, "claude", "full", "7d", 80, now + 500),
                ],
            )
        self.assertEqual(route.quota_snapshot(self.database, now), {"codex": 0})

    def test_model_specific_limits_constrain_only_the_corresponding_account(self):
        now = self.now
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executemany(
                "INSERT INTO quota VALUES (?,?,?,?,?,?)",
                [
                    (now, "claude", "alpha", "5h", 13, now + 500),
                    (now, "claude", "alpha", "7d", 14, now + 500),
                    (now, "claude", "alpha", "7d-opus", 100, now + 500),
                    (now, "claude", "beta", "5h", 88, now + 500),
                    (now, "claude", "beta", "7d", 89, now + 500),
                    (now, "claude", "beta", "7d-opus", 97, now + 500),
                    (now, "claude", "alpha", "7d-sonnet", 100, now - 1),
                    (
                        now - route.QUOTA_MAX_AGE_MS - 1,
                        "claude",
                        "beta",
                        "7d-sonnet",
                        100,
                        now + 500,
                    ),
                ],
            )
        quota = route.quota_snapshot(self.database, now)
        self.assertEqual(quota, {"claude": 86, "claude-opus": 3})
        self.assertEqual(
            route.available_advice(
                {route.OPUS, route.SONNET}, "design", "medium", 0, quota
            )[0],
            route.SONNET,
        )

    def test_exhausted_model_does_not_inherit_general_headroom(self):
        now = self.now
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executemany(
                "INSERT INTO quota VALUES (?,?,?,?,?,?)",
                [
                    (now, "claude", "alpha", "5h", 10, now + 500),
                    (now, "claude", "alpha", "7d", 20, now + 500),
                    (now, "claude", "alpha", "7d-opus", 100, now + 500),
                    (now, "claude", "alpha", "7d-sonnet", 95, now + 500),
                ],
            )
        quota = route.quota_snapshot(self.database, now)
        self.assertEqual(quota, {"claude": 80, "claude-opus": 0, "claude-sonnet": 5})
        self.assertIsNone(
            route.available_advice({route.OPUS}, "design", "medium", 0, quota)[0]
        )

    def test_role_retries_and_quota_respect_available_models(self):
        available = {route.SOL, route.LUNA, route.SONNET, route.ASTRA}
        advise = route.available_advice
        self.assertEqual(
            advise(available, "investigate", "medium", 0, {})[0], route.LUNA
        )
        self.assertEqual(advise(available, "review", "medium", 1, {})[0], route.ASTRA)
        self.assertEqual(advise(available, "implement", "high", 0, {})[0], route.SONNET)
        self.assertEqual(
            advise(available, "implement", "medium", 0, {"codex": 4})[0], route.SONNET
        )
        self.assertIsNone(
            advise({route.SOL}, "implement", "medium", 0, {"codex": 0})[0]
        )

    def test_explicit_model_wins_and_auto_requires_allowlist(self):
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--model",
                "custom",
                "--available",
                route.LUNA,
            ],
            check=True,
            text=True,
            capture_output=True,
        )
        self.assertEqual(
            json.loads(result.stdout),
            {
                "model": "custom",
                "reason": "explicit selection",
                "availability": "absent from supplied catalog",
            },
        )
        result = subprocess.run(
            [sys.executable, str(SCRIPT)], check=False, text=True, capture_output=True
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("live --available", result.stderr)

    def test_only_complete_matched_runs_are_reported(self):
        def write(label, model, revision, rows):
            path = self.root / label
            path.mkdir()
            (path / "results.json").write_text(
                json.dumps(
                    {
                        "commits": {"ref": revision, "skills-ref": "c" * 40},
                        "model": model,
                        "effort": "medium",
                        "case": "resume,commit",
                        "samples": "1",
                        "rows": rows,
                        "no-memory": True,
                    }
                )
            )

        rows = [
            {
                "id": case,
                "sample": 1,
                "score": score,
                "seconds": 2,
                "answer": "PRIVATE",
                "usage": {"input": 50},
            }
            for case, score in (("commit", 1), ("resume", 0.6))
        ]
        write("sol", route.SOL, "a" * 40, rows)
        write("luna-other-rev", route.LUNA, "b" * 40, rows)
        write("luna-partial", route.LUNA, "a" * 40, rows[:1])
        write(
            "luna-timed-out",
            route.LUNA,
            "a" * 40,
            [rows[0], rows[1] | {"timedOut": True}],
        )
        self.assertNotIn("models", route.benchmark_snapshot(self.root))
        write("luna-valid", route.LUNA, "a" * 40, rows)
        evidence = route.benchmark_snapshot(self.root)
        self.assertEqual(evidence["status"], "small sample, descriptive only")
        self.assertEqual(evidence["models"][route.LUNA]["mean_score"], 0.8)
        self.assertEqual(
            evidence["models"][route.LUNA]["observed_tokens"]["input"], 100
        )
        self.assertNotIn("PRIVATE", json.dumps(evidence))

    def test_quality_then_retries_on_identical_suites(self):
        def write(model, score, suite, retries):
            path = self.root / model
            path.mkdir(exist_ok=True)
            data = {
                "model": model,
                "suite": suite,
                "effort": "medium",
                "case": "fix",
                "samples": "3",
                "commits": {"ref": "a" * 40, "skills-ref": "b" * 40},
                "rows": [
                    {"id": "fix", "sample": i, "score": score, "seconds": 3}
                    for i in [1, 2, 3]
                ],
                "retries": [{"id": "fix", "sample": 1, "seconds": 1}] * retries,
            }
            (path / "results.json").write_text(json.dumps(data))

        def advice():
            return route.benchmark_for_cases(
                self.root, ["fix"], [route.SOL, route.LUNA]
            )

        write(route.SOL, 1, "a", 1)
        write(route.LUNA, 1, "b", 0)
        self.assertEqual(advice()[1], [])
        write(route.LUNA, 1, "a", 0)
        evidence, ranked = advice()
        self.assertEqual(ranked, [route.LUNA, route.SOL])
        self.assertEqual(evidence["effort"], "medium")
        self.assertEqual(evidence["models"][route.SOL]["seconds"]["total"], 10)
        write(route.LUNA, 0.5, "a", 0)
        self.assertEqual(advice()[1][0], route.SOL)
        (self.root / route.SOL / "exclude-from-routing").touch()
        self.assertEqual(advice()[1], [])


if __name__ == "__main__":
    unittest.main()
