"""Recommend a worker from a live allowlist and locally observed quota."""

import argparse
import json
import re
import sqlite3
import time
from collections import defaultdict
from contextlib import closing
from itertools import product
from pathlib import Path
from statistics import mean

SOL = "gpt-6.2-sol"
LUNA = "gpt-6-luna"
ASTRA = "gpt-6.3-astra"
HAIKU = "claude-haiku-5-5"
SONNET = "claude-sonnet-5-6"
OPUS = "claude-opus-5-6"
WINDOWS = {"5h", "7d"}
MODEL_WINDOWS = {"claude-opus": "7d-opus", "claude-sonnet": "7d-sonnet"}
QUOTA_MAX_AGE_MS = 15 * 60 * 1000


def quota_snapshot(database, now):
    """Report provider and model headroom using the best complete account."""
    grouped = defaultdict(dict)
    try:
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute(
                """
                SELECT provider, account, kind, used_percent, resets_ms, time_ms
                FROM (
                  SELECT *, row_number() OVER (
                    PARTITION BY provider, account, kind ORDER BY time_ms DESC, rowid DESC
                  ) AS latest
                  FROM quota WHERE time_ms <= ?
                    AND (kind IN ('5h', '7d') OR
                         (provider = 'claude' AND kind IN ('7d-opus', '7d-sonnet')))
                    AND provider IN ('codex', 'claude')
                ) WHERE latest = 1
                """,
                (now,),
            )
            for provider, account, kind, used, resets, sampled in rows:
                windows = grouped[provider].setdefault(account, {})
                if (
                    sampled >= now - QUOTA_MAX_AGE_MS
                    and isinstance(resets, int)
                    and resets > now
                    and isinstance(used, (int, float))
                    and 0 <= used <= 100
                ):
                    windows[kind] = 100 - used
    except sqlite3.Error:
        return {}

    report = {}
    for provider, accounts in grouped.items():
        report[provider] = account_headroom(accounts.values())
        if provider == "claude":
            for model, extra in MODEL_WINDOWS.items():
                if any(extra in values for values in accounts.values()):
                    report[model] = account_headroom(accounts.values(), extra)
    return {
        name: capacity
        for name, capacity in report.items()
        if capacity is not None or name in MODEL_WINDOWS
    }


def account_headroom(accounts, extra=None):
    paired = []
    for values in accounts:
        if values.keys() >= WINDOWS:
            paired.append(min(values["5h"], values["7d"], values.get(extra, 100)))
    if paired and (max(paired) > 0 or len(paired) == len(accounts)):
        return round(max(paired), 2)
    return None


def fit(role, difficulty, retries):
    if difficulty == "high" or retries:
        return {
            "lookup": (SONNET, SOL, OPUS, ASTRA),
            "implement": (SONNET, ASTRA, OPUS, SOL),
            "review": (ASTRA, OPUS, SOL, SONNET),
            "investigate": (ASTRA, OPUS, LUNA, SONNET),
            "design": (OPUS, ASTRA, SONNET, LUNA),
        }[role]
    return {
        "lookup": (HAIKU, SOL, SONNET, LUNA),
        "implement": (SOL, SONNET, ASTRA, OPUS),
        "review": (SOL, SONNET, ASTRA, OPUS),
        "investigate": (LUNA, SOL, SONNET, OPUS),
        "design": (OPUS, ASTRA, SONNET, LUNA),
    }[role]


def available_advice(available, role, difficulty, retries, quota):
    def headroom(model):
        for model_prefix in MODEL_WINDOWS:
            if model.startswith(model_prefix + "-") and model_prefix in quota:
                return quota[model_prefix]
        return quota.get("claude" if model.startswith("claude-") else "codex")

    candidates = [m for m in fit(role, difficulty, retries) if m in available]
    for model in candidates:
        capacity = headroom(model)
        if capacity is None or capacity > 10:
            note = (
                "quota unknown"
                if capacity is None
                else "paired quota windows leave headroom"
            )
            return model, f"role and difficulty preference, {note}"
    for model in candidates:
        if headroom(model) > 0:
            return model, "only accounts with low observed headroom fit the role"
    return None, "no eligible model with usable or unknown headroom fits the role"


def comparable_run(data):
    pins = data.get("commits", {})
    revisions = (pins.get("ref"), pins.get("skills-ref"))
    if not all(
        isinstance(pin, str) and re.fullmatch(r"[a-f0-9]{40,64}", pin)
        for pin in revisions
    ):
        return None
    samples = int(data["samples"])
    cases = sorted(set(data["case"].split(",")))
    rows = data["rows"]
    if samples < 1 or samples > 1000 or not cases or "" in cases:
        return None
    keys = [(row["id"], row["sample"]) for row in rows]
    if len(keys) != len(set(keys)) or set(keys) != set(
        product(cases, range(1, samples + 1))
    ):
        return None
    if any(
        row.get("error") or row.get("timedOut") or not 0 <= row["score"] <= 1
        for row in rows
    ):
        return None
    latencies = [row.get("seconds") for row in rows]
    usage = {
        field: [row.get("usage", {}).get(field) for row in rows]
        for field in ("input", "cacheRead", "cacheWrite", "output")
    }
    return (
        (
            *revisions,
            tuple(cases),
            samples,
            data["effort"],
            bool(data.get("no-memory")),
        ),
        {
            "samples_per_case": samples,
            "case_count": len(cases),
            "mean_score": round(mean(row["score"] for row in rows), 4),
            "mean_seconds": (
                round(mean(latencies), 2)
                if all(
                    isinstance(value, (int, float)) and value >= 0
                    for value in latencies
                )
                else None
            ),
            "observed_tokens": {
                field: sum(values)
                if all(isinstance(value, int) and value >= 0 for value in values)
                else None
                for field, values in usage.items()
            },
            "perfect_trials": sum(row["score"] == 1 for row in rows),
            "trials": len(rows),
        },
    )


def benchmark_snapshot(directory):
    runs = defaultdict(dict)
    files = sorted(
        directory.glob("*/results.json"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    for result in files:
        try:
            data = json.loads(result.read_text())
            model = data.get("model")
            if model not in (SOL, LUNA):
                continue
            run = comparable_run(data)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
        if run is None:
            continue
        key, summary = run
        runs[key].setdefault(model, summary)
        if set(runs[key]) == {SOL, LUNA}:
            limits = (
                "small sample, descriptive only"
                if summary["samples_per_case"] < 3 or summary["case_count"] < 3
                else "descriptive results for the evaluated cases only"
            )
            return {"status": limits, "effort": key[4], "models": runs[key]}
    return {"status": "no complete matched pinned Sol and Luna trials"}


def nonnegative(value):
    count = int(value)
    if count < 0:
        raise argparse.ArgumentTypeError("expected a nonnegative retry count")
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", help="preserve an explicitly requested model")
    parser.add_argument(
        "--available",
        action="append",
        default=[],
        metavar="MODEL",
        help="live model ID, repeat for each eligible model",
    )
    parser.add_argument(
        "--role",
        choices=("lookup", "implement", "review", "investigate", "design"),
        default="implement",
    )
    parser.add_argument(
        "--difficulty", choices=("low", "medium", "high"), default="medium"
    )
    parser.add_argument(
        "--retries",
        type=nonnegative,
        default=0,
        help="unsuccessful attempts attributable to model capability",
    )
    parser.add_argument(
        "--quota-db",
        type=Path,
        default=Path.home() / ".local/state/broxy-pilot/broxy.db",
    )
    parser.add_argument(
        "--eval-dir",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "evals/agent-behaviour/var",
    )
    args = parser.parse_args()
    if args.model is not None:
        print(
            json.dumps(
                {
                    "model": args.model,
                    "reason": "explicit selection",
                    "availability": (
                        "listed"
                        if args.model in args.available
                        else "absent from supplied catalog"
                        if args.available
                        else "unchecked"
                    ),
                },
                indent=2,
            )
        )
        return 0
    if not args.available:
        parser.error(
            "provide a live --available model allowlist or an explicit --model"
        )
    quota = quota_snapshot(
        args.quota_db.expanduser().resolve(), time.time_ns() // 1_000_000
    )
    model, reason = available_advice(
        set(args.available), args.role, args.difficulty, args.retries, quota
    )
    print(
        json.dumps(
            {
                "model": model,
                "reason": reason,
                "provider_headroom_percent": {
                    p: quota.get(p) for p in ("codex", "claude")
                },
                "model_headroom_percent": {
                    name: quota[name] for name in MODEL_WINDOWS if name in quota
                },
                "benchmark": benchmark_snapshot(args.eval_dir.expanduser()),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
