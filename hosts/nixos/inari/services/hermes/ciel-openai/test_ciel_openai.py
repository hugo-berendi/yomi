"""Offline tests: every path against loopback mocks, with synthetic data only.

Run: python3 -I test_ciel_openai.py (the directory is put on sys.path below).
CIEL_OPENAI_CONFIG_JSON, when set, is the configuration Nix generates for
inari; it is checked to keep live use off.
"""

import concurrent.futures
import contextlib
import datetime as dt
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from ciel_openai import budget, client, features  # noqa: E402
from ciel_openai.budget import BudgetError, BudgetExceeded, LedgerFrozen  # noqa: E402
from ciel_openai.client import Ambiguous, Disabled, Rejected, Settings  # noqa: E402
from mock_servers import ALLOWED_FEED, Mock  # noqa: E402

TODAY = dt.date(2026, 12, 15)
M = 1_000_000  # µ$ per dollar
PRICES = {
    "text_input_per_mtok": 100_000,
    "text_output_per_mtok": 500_000,
    "tts_per_mchar": 15_000_000,
    "embed_per_mtok": 20_000,
    "transcribe_per_minute": 6_000,
}
BUDGETS = {
    "initial": {
        "total": 16 * M,
        "news": 6 * M,
        "voice": 4 * M,
        "docs": 2 * M,
        "embedding": 1 * M,
        "experiments": 3 * M,
    },
    "monthly": {
        "total": 20 * M,
        "news": 7_500_000,
        "voice": 5 * M,
        "docs": 2_500_000,
        "embedding": 1_250_000,
        "experiments": 3_750_000,
    },
}


def wav(seconds: float) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\0\0" * int(8000 * seconds))
    return out.getvalue()


def pdf(text: str) -> bytes:
    """A one-page PDF with real text, built by hand with a correct xref."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


class Base(unittest.TestCase):
    def setUp(self):
        self.mock = Mock()
        self.addCleanup(self.mock.close)
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "inbox").mkdir()
        (self.tmp / "miniflux-token").write_text("miniflux-test\n")
        self.raw = {
            "live": False,
            "base_url": self.mock.url + "/v1",
            "phase": "initial",
            "budgets_microusd": json.loads(json.dumps(BUDGETS)),
            "prices_microusd": dict(PRICES),
            "prices_verified_on": "2026-12-15",
            "max_call_microusd": 500_000,
            "models": {
                "text": "gpt-6-luna",
                "tts": "tts-1",
                "transcription": "whisper-1",
                "embedding": "text-embedding-3-small",
            },
            "state_dir": str(self.tmp / "state"),
            "inbox": str(self.tmp / "inbox"),
            "key_file": None,
            "billing_hard_limit": None,
            "miniflux": {
                "url": self.mock.url,
                "token_file": str(self.tmp / "miniflux-token"),
                "allowed_feeds": [ALLOWED_FEED],
            },
        }
        self.clock_value = dt.datetime(2026, 12, 15, 12, tzinfo=dt.UTC)

    def settings(self, **changes):
        raw = {**self.raw, **changes}
        return Settings(raw, today=TODAY, clock=lambda: self.clock_value)

    def used(self, category):
        return self.settings().ledger().status()["used_microusd"][category]

    def inbox(self, name, data):
        (self.tmp / "inbox" / name).write_bytes(data)
        return name, hashlib.sha256(data).hexdigest()


class Gate(Base):
    def test_offline_refuses_anything_but_loopback(self):
        for url in (
            "https://api.openai.com/v1",
            "http://192.168.178.2/v1",
            "http://localhost.evil/v1",
        ):
            with self.assertRaises(Disabled):
                features.speak(self.settings(base_url=url), "Hallo")
        self.assertEqual(self.mock.requests, [])

    def test_live_needs_official_endpoint_verified_limit_and_key(self):
        key = self.tmp / "key"
        key.write_text("sk-test-not-real\n")
        good = {"usd_cents": 1600, "scope": "project", "verified_on": "2026-12-15"}
        cases = [
            {"billing_hard_limit": None, "key_file": str(key)},
            {"billing_hard_limit": {**good, "usd_cents": 1601}, "key_file": str(key)},
            {
                "billing_hard_limit": {**good, "scope": "organization-alerts"},
                "key_file": str(key),
            },
            {
                "billing_hard_limit": {**good, "verified_on": "2027-01-01"},
                "key_file": str(key),
            },
            {"billing_hard_limit": good, "key_file": str(self.tmp / "missing")},
            {
                "billing_hard_limit": good,
                "key_file": str(key),
                "base_url": self.mock.url + "/v1",
            },
        ]
        for case in cases:
            with self.subTest(case=case), self.assertRaises(Disabled):
                self.settings(
                    live=True, **({"base_url": client.OFFICIAL} | case)
                ).gate()
        # All conditions met: the gate opens (nothing is sent in this test).
        self.assertEqual(
            self.settings(
                live=True,
                base_url=client.OFFICIAL,
                billing_hard_limit=good,
                key_file=str(key),
            ).gate(),
            PRICES,
        )
        # The monthly phase allows a higher limit, but only after the transition.
        monthly = {
            "live": True,
            "base_url": client.OFFICIAL,
            "key_file": str(key),
            "billing_hard_limit": {**good, "usd_cents": 2000},
        }
        with self.assertRaises(Disabled):
            self.settings(**monthly).gate()
        self.settings(**monthly, phase="monthly").gate()
        self.assertEqual(self.mock.requests, [])

    def test_bad_prices_fail_closed(self):
        bad = [
            {k: v for k, v in PRICES.items() if k != "tts_per_mchar"},
            {**PRICES, "tts_per_mchar": 15.0},
            {**PRICES, "embed_per_mtok": 0},
            {**PRICES, "text_output_per_mtok": 500_000_000},
            {**PRICES, "surprise": 1},
        ]
        for prices in bad:
            with self.subTest(prices=prices), self.assertRaises(BudgetError):
                self.settings(prices_microusd=prices).gate()
        for verified in ("2026-09-01", "2027-01-01", None, "yesterday"):
            with self.subTest(verified=verified), self.assertRaises(BudgetError):
                self.settings(prices_verified_on=verified).gate()
        self.assertEqual(self.mock.requests, [])

    def test_bad_allocations_fail_closed(self):
        broken = json.loads(json.dumps(BUDGETS))
        broken["initial"]["news"] += 1
        for changes in (
            {"budgets_microusd": broken},
            {"phase": "forever"},
            {"phase": None},
        ):
            with self.subTest(changes=changes), self.assertRaises(BudgetError):
                self.settings(**changes).gate()


class Ledger(Base):
    def test_concurrent_reservations_never_exceed_the_allocation(self):
        raw = json.loads(json.dumps(BUDGETS))
        raw["initial"].update(
            news=5000,
            total=5000
            + sum(
                raw["initial"][c] for c in ("voice", "docs", "embedding", "experiments")
            ),
        )
        settings = self.settings(budgets_microusd=raw)
        barrier = threading.Barrier(20)

        def attempt(_):
            ledger = settings.ledger()
            barrier.wait()
            try:
                ledger.reserve("news", 1000, "race")
                return True
            except BudgetExceeded:
                return False

        with concurrent.futures.ThreadPoolExecutor(20) as pool:
            results = list(pool.map(attempt, range(20)))
        self.assertEqual(results.count(True), 5)
        self.assertEqual(settings.ledger().status()["used_microusd"]["news"], 5000)

    def test_concurrent_processes_are_serialized(self):
        raw = json.loads(json.dumps(BUDGETS))
        raw["initial"].update(
            news=3000,
            total=3000
            + sum(
                raw["initial"][c] for c in ("voice", "docs", "embedding", "experiments")
            ),
        )
        script = (
            "import sys, json, datetime as dt; sys.path.insert(0, sys.argv[1]);"
            "from ciel_openai.client import Settings; from ciel_openai.budget import BudgetExceeded;"
            "s = Settings(json.loads(sys.argv[2]), today=dt.date(2026,12,15));"
            "l = s.ledger()\ntry:\n l.reserve('news', 1000, 'p'); print('ok')\nexcept BudgetExceeded: print('no')"
        )
        config = json.dumps({**self.raw, "budgets_microusd": raw})
        procs = [
            subprocess.Popen(
                [sys.executable, "-I", "-c", script, str(HERE), config],
                stdout=subprocess.PIPE,
                text=True,
            )
            for _ in range(8)
        ]
        outputs = [p.communicate(timeout=60)[0].strip() for p in procs]
        self.assertEqual(outputs.count("ok"), 3, outputs)

    def test_per_call_cap(self):
        with self.assertRaises(BudgetExceeded):
            self.settings(max_call_microusd=10).ledger().reserve("news", 11, "big")

    def test_stale_reservations_stay_counted(self):
        self.settings().ledger().reserve("docs", 1234, "crashed before settling")
        self.assertEqual(self.used("docs"), 1234)

    def test_tampered_or_corrupt_ledger_freezes(self):
        ledger = self.settings().ledger()
        with contextlib.closing(sqlite3.connect(ledger.path)) as db, db:
            db.execute(
                "INSERT INTO reservations(period,category,amount,state,detail,created_at) VALUES('initial','gifts',5,'reserved','x','now')"
            )
        with self.assertRaises(LedgerFrozen):
            ledger.reserve("news", 1, "x")
        Path(ledger.path).write_bytes(b"this is not sqlite" * 100)
        with self.assertRaises(sqlite3.DatabaseError):
            self.settings().ledger().reserve("news", 1, "x")
        result = self._cli_status()
        self.assertIn("refused", result)

    def test_double_close_freezes(self):
        ledger = self.settings().ledger()
        rid = ledger.reserve("news", 10, "x")
        ledger.settle(rid, 5)
        ledger.release(rid)
        with self.assertRaises(LedgerFrozen):
            ledger.reserve("news", 1, "x")

    def test_monthly_periods_reset_and_initial_is_separate(self):
        self.settings(max_call_microusd=10 * M).ledger().reserve(
            "news", 6 * M - 10, "initial spend"
        )
        with self.assertRaises(BudgetExceeded):
            self.settings().ledger().reserve("news", 11, "over")
        monthly = self.settings(phase="monthly", max_call_microusd=10 * M).ledger()
        monthly.reserve("news", 7_500_000, "december")
        with self.assertRaises(BudgetExceeded):
            monthly.reserve("news", 1, "still december")
        self.clock_value = dt.datetime(2027, 1, 1, 0, 0, 1, tzinfo=dt.UTC)
        self.assertEqual(monthly.period(), "2027-01")
        monthly.reserve("news", 1, "january")

    def _cli_status(self):
        path = self.tmp / "config.json"
        path.write_text(
            json.dumps({**self.raw, "prices_verified_on": dt.date.today().isoformat()})
        )
        out = subprocess.run(
            [sys.executable, "-P", "-m", "ciel_openai", "status"],
            cwd=HERE,
            env={
                **os.environ,
                "CIEL_OPENAI_CONFIG": str(path),
                "PYTHONPATH": str(HERE),
            },
            capture_output=True,
            text=True,
            check=False,
        )
        return json.loads(out.stdout)


class News(Base):
    def test_digest_filters_allowlist_dedupes_and_settles_measured_cost(self):
        result = features.news_digest(self.settings(), limit=10)
        sent = self.mock.posts("/responses")
        self.assertEqual(len(sent), 1)
        body = sent[0][3].decode()
        self.assertNotIn("SECRET", body)
        self.assertNotIn("Duplikat", body)
        self.assertEqual(
            [i["ids"] for i in result["items"]], [[1, 3]]
        )  # 999 was invented and dropped
        usage = json.loads(
            json.dumps({"input_tokens": len(sent[0][3]) // 4, "output_tokens": 40})
        )
        self.assertEqual(self.used("news"), budget.text_cost(PRICES, usage))
        # Miniflux is only read; nothing marks entries read.
        self.assertEqual(
            [r[0] for r in self.mock.requests if not r[1].startswith("/v1/responses")],
            ["GET"],
        )

    def test_digest_can_index_for_semantic_search(self):
        features.news_digest(self.settings(), index=True)
        self.assertGreater(self.used("news"), 0)
        found = features.semantic_search(self.settings(), "Landtag Haushalt")["results"]
        self.assertTrue(found[0]["source"].startswith("news:"))
        self.assertGreater(self.used("embedding"), 0)

    def test_miniflux_must_be_loopback_with_a_token(self):
        with self.assertRaises(Disabled):
            features.news_digest(
                self.settings(
                    miniflux={**self.raw["miniflux"], "url": "https://rss.example.org"}
                )
            )
        with self.assertRaises(Disabled):
            features.news_digest(
                self.settings(miniflux={**self.raw["miniflux"], "token_file": None})
            )
        self.assertEqual(self.mock.requests, [])

    def test_exhausted_category_sends_nothing(self):
        raw = json.loads(json.dumps(BUDGETS))
        raw["initial"].update(
            news=10,
            total=10
            + sum(
                raw["initial"][c] for c in ("voice", "docs", "embedding", "experiments")
            ),
        )
        with self.assertRaises(BudgetExceeded):
            features.news_digest(self.settings(budgets_microusd=raw))
        self.assertEqual(self.mock.posts(), [])

    def test_failures_charge_or_release_and_never_retry(self):
        expectations = {
            "reject": (Rejected, False),
            "error": (Ambiguous, True),
            "garbage": (Ambiguous, True),
            "slow": (Ambiguous, True),
        }
        old_timeout = client.TIMEOUT
        client.TIMEOUT = 0.5
        self.addCleanup(setattr, client, "TIMEOUT", old_timeout)
        for mode, (error, charged) in expectations.items():
            with self.subTest(mode=mode):
                self.mock.mode["/responses"] = mode
                before_used, before_posts = (
                    self.used("news"),
                    len(self.mock.posts("/responses")),
                )
                with self.assertRaises(error):
                    features.news_digest(self.settings())
                self.assertEqual(len(self.mock.posts("/responses")) - before_posts, 1)
                self.assertEqual(self.used("news") > before_used, charged)

    def test_missing_usage_charges_the_whole_reservation(self):
        self.mock.mode["/responses"] = "no_usage"
        features.news_digest(self.settings())
        with contextlib.closing(sqlite3.connect(self.settings().ledger().path)) as db:
            status_row = db.execute(
                "SELECT amount, charged FROM reservations"
            ).fetchone()
        self.assertEqual(status_row[0], status_row[1])

    def test_cost_above_bound_freezes_spending(self):
        self.mock.mode["/responses"] = "overrun"
        features.news_digest(self.settings())
        with self.assertRaises(LedgerFrozen):
            features.news_digest(self.settings())
        self.assertIsNotNone(self.settings().ledger().status()["frozen"])
        self.assertEqual(len(self.mock.posts("/responses")), 1)


class Files(Base):
    def test_transcribe_bound_by_content_and_whole_minutes(self):
        name, digest = self.inbox("memo.wav", wav(61))
        self.assertEqual(
            features.transcribe(self.settings(), name, digest)["text"],
            "synthetische Aufnahme",
        )
        self.assertEqual(self.used("voice"), 2 * PRICES["transcribe_per_minute"])
        (self.tmp / "inbox" / name).write_bytes(
            wav(5)
        )  # changed after the hash was taken
        with self.assertRaises(features.Refused):
            features.transcribe(self.settings(), name, digest)
        self.assertEqual(len(self.mock.posts("/audio/transcriptions")), 1)

    def test_only_inbox_files_no_symlinks_no_other_formats(self):
        outside = self.tmp / "vault.wav"
        outside.write_bytes(wav(1))
        digest = hashlib.sha256(outside.read_bytes()).hexdigest()
        (self.tmp / "inbox" / "link.wav").symlink_to(outside)
        for path in (str(outside), "../vault.wav", "link.wav"):
            with self.subTest(path=path), self.assertRaises(features.Refused):
                features.transcribe(self.settings(), path, digest)
        name, digest = self.inbox("memo.mp3", b"ID3 not a wav")
        with self.assertRaises(features.Refused):
            features.transcribe(self.settings(), name, digest)
        self.assertEqual(self.mock.posts(), [])

    def test_speak_writes_audio_and_charges_the_exact_bound(self):
        result = features.speak(self.settings(), "Guten Morgen, Hugo.")
        self.assertTrue(Path(result["path"]).read_bytes().startswith(b"ID3"))
        self.assertEqual(
            self.used("voice"), budget.tts_bound(PRICES, "Guten Morgen, Hugo.")
        )
        with self.assertRaises(features.Refused):
            features.speak(self.settings(), "x" * 5000)

    def test_pdf_extract_is_local_until_summarize(self):
        name, digest = self.inbox(
            "brief.pdf", pdf("Rechnung 42 EUR faellig am 1. Januar")
        )
        result = features.pdf_extract(self.settings(), name, digest)
        self.assertIn("Rechnung 42 EUR", result["text"])
        self.assertEqual(self.mock.posts(), [])
        features.pdf_extract(self.settings(), name, digest, summarize=True)
        self.assertEqual(len(self.mock.posts("/responses")), 1)
        self.assertGreater(self.used("docs"), 0)

    def test_index_document_then_search(self):
        name, digest = self.inbox(
            "notes.txt", "Synthetische Notiz über Fahrradwege an der Isar.\n".encode()
        )
        self.assertEqual(
            features.index_document(self.settings(), name, digest), {"chunks": 1}
        )
        found = features.semantic_search(self.settings(), "Fahrradwege Isar")["results"]
        self.assertEqual(found[0]["source"], f"doc:{digest[:12]}#0")


class Experiment(Base):
    def test_synthetic_experiment_scores_and_charges_its_own_category(self):
        result = features.experiment_run(self.settings(), threshold=0.4)
        self.assertGreaterEqual(result["recall"], 0.5)
        self.assertGreater(self.used("experiments"), 0)
        self.assertEqual(self.used("news"), 0)


class Mcp(Base):
    def test_stdio_server_lists_tools_and_refuses_when_offline(self):
        try:
            import mcp  # noqa: F401
        except ImportError:
            self.skipTest("mcp not installed")
        path = self.tmp / "config.json"
        path.write_text(
            json.dumps(
                {
                    **self.raw,
                    "base_url": "https://api.openai.com/v1",
                    "prices_verified_on": dt.date.today().isoformat(),
                }
            )
        )
        messages = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "0"},
                },
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "speak", "arguments": {"text": "Hallo"}},
            },
        ]
        proc = subprocess.Popen(
            [sys.executable, "-P", "-m", "ciel_openai", "mcp"],
            cwd=HERE,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={
                **os.environ,
                "CIEL_OPENAI_CONFIG": str(path),
                "PYTHONPATH": str(HERE),
            },
            text=True,
        )
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.kill)
        replies = {}
        for message in messages:
            proc.stdin.write(json.dumps(message) + "\n")
            proc.stdin.flush()
            if "id" in message:
                reply = json.loads(proc.stdout.readline())
                replies[reply["id"]] = reply
        proc.stdin.close()
        proc.wait(timeout=30)
        names = {t["name"] for t in replies[2]["result"]["tools"]}
        self.assertEqual(
            names,
            {
                "budget_status",
                "news_digest",
                "speak",
                "transcribe",
                "pdf_extract",
                "index_document",
                "semantic_search",
                "experiment_run",
            },
        )
        self.assertIn("live OpenAI use is disabled", json.dumps(replies[3]["result"]))
        self.assertEqual(self.mock.requests, [])


class Deployed(unittest.TestCase):
    """The configuration inari would run, when the check passes it in."""

    def test_inari_config_keeps_live_off(self):
        raw = os.environ.get("CIEL_OPENAI_CONFIG_JSON")
        if not raw:
            self.skipTest("no deployed configuration given")
        settings = Settings(json.loads(Path(raw).read_text()), today=TODAY)
        self.assertFalse(settings.live)
        self.assertEqual(settings.base_url, client.OFFICIAL)
        allocation = budget.check_allocations(settings.budgets, settings.phase)
        self.assertEqual(settings.phase, "initial")
        self.assertEqual(allocation, BUDGETS["initial"])
        with self.assertRaises(Disabled):
            settings.gate()


class N8nTemplate(unittest.TestCase):
    def test_template_is_inactive_manual_and_offline(self):
        workflow = json.loads((HERE / "n8n-template.json").read_text())
        self.assertIs(workflow["active"], False)
        types = [n["type"] for n in workflow["nodes"]]
        self.assertIn("n8n-nodes-base.manualTrigger", types)
        self.assertFalse(
            [
                t
                for t in types
                if "schedule" in t.lower()
                or "webhook" in t.lower()
                or "cron" in t.lower()
            ]
        )
        text = json.dumps(workflow)
        self.assertNotIn("credentials", text)
        self.assertNotIn("api.openai.com", text)
        allowed = {
            "n8n-nodes-base.manualTrigger",
            "n8n-nodes-base.executeCommand",
            "n8n-nodes-base.code",
        }
        self.assertLessEqual(set(types), allowed)
        commands = [
            n["parameters"]["command"].split()
            for n in workflow["nodes"]
            if n["type"].endswith("executeCommand")
        ]
        self.assertTrue(commands)
        for command in commands:
            self.assertEqual(command[0], "ciel-openai")
            self.assertIn(command[1], {"status", "news-digest"})
        names = {n["name"] for n in workflow["nodes"]}
        for source, out in workflow["connections"].items():
            self.assertIn(source, names)
            self.assertLessEqual(
                {c["node"] for branch in out["main"] for c in branch}, names
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
