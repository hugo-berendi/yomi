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

    def add_quota(self, *rows):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.executemany("INSERT INTO quota VALUES (?,?,?,?,?,?)", rows)

    def test_quota_state_tells_live_stale_and_unavailable_apart(self):
        now = self.now
        missing = route.quota_state(self.root / "absent.db", now)
        self.assertEqual(missing["quota_status"], "unavailable")
        self.assertIsNone(missing["quota_sample_age_seconds"])
        self.assertEqual(
            route.quota_state(self.database, now)["quota_status"], "unavailable"
        )
        self.add_quota((now - 2000, "codex", "a", "5h", 10, now + 10**7))
        self.assertEqual(route.quota_state(self.database, now)["quota_status"], "live")
        old = route.quota_state(self.database, now + route.QUOTA_MAX_AGE_MS)
        self.assertEqual(old["quota_status"], "stale")
        self.assertEqual(old["quota_sample_age_seconds"], 902)
        self.assertIsNone(old["next_capacity"])

    def test_reset_time_waits_for_every_exhausted_window_of_the_first_account(self):
        now = self.now
        self.add_quota(
            (now, "codex", "a", "5h", 100, now + 60_000),
            (now, "codex", "a", "7d", 100, now + 120_000),
            (now, "codex", "b", "5h", 100, now + 300_000),
            (now, "codex", "b", "7d", 40, now + 900_000),
            (now, "claude", "c", "5h", 100, now + 90_000),
            (now, "claude", "c", "7d", 10, now + 900_000),
            (now, "claude", "c", "7d-opus", 100, now - 1),
        )
        state = route.quota_state(self.database, now)
        self.assertEqual(state["next_capacity"]["provider"], "claude")
        self.assertEqual(state["exhausted_until"]["codex"], "1970-01-01T02:48:40+00:00")
        self.add_quota((now, "claude", "d", "5h", 0, None))
        self.assertNotIn(
            "claude", route.quota_state(self.database, now)["exhausted_until"]
        )

    def test_unused_window_without_reset_counts_as_headroom(self):
        now = self.now
        self.add_quota(
            (now, "claude", "a", "5h", 0, None),
            (now, "claude", "a", "7d", 20, now + 500),
        )
        self.assertEqual(route.quota_snapshot(self.database, now), {"claude": 80})

    def test_used_window_without_reset_still_constrains_routing(self):
        now = self.now
        self.add_quota(
            (now, "claude", "a", "5h", 15, None),
            (now, "claude", "a", "7d", 20, now + 500),
            (now, "claude", "a", "7d-opus", 100, None),
        )
        quota = route.quota_snapshot(self.database, now)
        self.assertEqual(quota, {"claude": 80, "claude-opus": 0})
        self.assertIsNone(
            route.available_advice({route.OPUS}, "design", "medium", 0, quota)[0]
        )
        self.add_quota((now, "claude", "a", "7d", 100, None))
        quota = route.quota_snapshot(self.database, now)
        self.assertEqual(quota["claude"], 0)
        self.assertIsNone(route.quota_state(self.database, now)["next_capacity"])

    def test_split_respects_quota_of_eligible_model(self):
        now = route.time.time_ns() // 1_000_000
        self.add_quota(
            (now, "codex", "a", "5h", 0, None),
            (now, "codex", "a", "7d", 0, None),
            (now, "claude", "b", "5h", 0, None),
            (now, "claude", "b", "7d", 0, None),
            (now, "claude", "b", "7d-opus", 75, now + 60_000),
        )

        def advise():
            return json.loads(
                subprocess.check_output(
                    [
                        sys.executable,
                        str(SCRIPT),
                        "--role",
                        "design",
                        "--available",
                        route.OPUS,
                        "--parts",
                        "4",
                        "--quota-db",
                        str(self.database),
                        "--t3-db",
                        str(self.root / "absent.sqlite"),
                        "--eval-dir",
                        str(self.root),
                    ],
                    text=True,
                )
            )

        advice = advise()
        self.assertEqual(advice["model"], route.OPUS)
        self.assertEqual(advice["split"]["workers"], 2)
        self.add_quota((now, "claude", "b", "7d-opus", 100, now + 60_000))
        advice = advise()
        self.assertIsNone(advice["model"])
        self.assertEqual(advice["split"]["advice"], "solo")

    def test_split_advice(self):
        def advise(parts=4, dependent=False, shared=False, headroom=None, history=None):
            found = route.split_advice(parts, dependent, shared, headroom, history)
            return found["advice"], found["workers"]

        self.assertEqual(advise(headroom=80), ("swarm", 4))
        self.assertEqual(advise(dependent=True, headroom=80), ("solo", 1))
        self.assertEqual(advise(shared=True, headroom=80), ("solo", 1))
        self.assertEqual(advise(parts=1, headroom=80), ("solo", 1))
        self.assertEqual(advise(parts=None, headroom=80), ("solo", 1))
        self.assertEqual(advise(headroom=8), ("solo", 1))
        self.assertEqual(advise(headroom=25), ("swarm", 2))
        self.assertEqual(advise(), ("swarm", 2))
        flaky = {"runs": 20, "failed": 8}
        self.assertEqual(advise(headroom=80, history=flaky), ("swarm", 2))

    def test_worker_history_counts_only_delegated_runs(self):
        t3 = self.root / "t3.sqlite"
        with closing(sqlite3.connect(t3)) as db, db:
            db.executescript("""
                CREATE TABLE orchestration_v2_projection_subagents(
                  child_thread_id TEXT, started_at TEXT);
                CREATE TABLE orchestration_v2_projection_runs(
                  thread_id TEXT, status TEXT);
                INSERT INTO orchestration_v2_projection_subagents VALUES
                  ('a', '1970-01-01T02:00:00.000Z'), ('b', '1970-01-01T02:00:00.000Z');
                INSERT INTO orchestration_v2_projection_runs VALUES
                  ('a', 'completed'), ('b', 'failed'), ('root', 'failed');
            """)
        self.assertEqual(route.worker_history(t3, self.now), {"runs": 2, "failed": 1})
        self.assertIsNone(route.worker_history(self.root / "absent", self.now))

    def test_explicit_model_wins_over_split_advice(self):
        result = subprocess.run(
            [
                sys.executable,
                str(SCRIPT),
                "--model",
                "my-model",
                "--parts",
                "3",
                "--shared-files",
                "--quota-db",
                str(self.root / "absent.db"),
                "--t3-db",
                str(self.root / "absent.sqlite"),
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        advice = json.loads(result.stdout)
        self.assertEqual(advice["model"], "my-model")
        self.assertEqual(advice["split"]["advice"], "solo")
        self.assertEqual(advice["quota_status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
