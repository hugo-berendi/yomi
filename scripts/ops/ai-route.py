"""Recommend a worker from a live allowlist and locally observed quota."""

import argparse
import json
import re
import sqlite3
import time
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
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
MIN_CASE_SAMPLES = 3
LOW_HEADROOM = 10
SCARCE_HEADROOM = 30
MAX_WORKERS = 4
MIN_WORKER_RUNS = 10
HIGH_WORKER_FAILURE = 0.25
CATEGORY_ROLES = {
    "agents": "implement",
    "autonomy": "implement",
    "diagnose": "investigate",
    "discipline": "implement",
    "implement": "implement",
    "nix": "investigate",
    "questions": "lookup",
    "review": "review",
    "triage": "review",
}


def usable_sample(used, resets, sampled, now):
    """A fresh sample can measure usage without a known reset time."""
    return (
        sampled >= now - QUOTA_MAX_AGE_MS
        and isinstance(used, (int, float))
        and 0 <= used <= 100
        and (resets is None or isinstance(resets, int) and resets > now)
    )


def quota_rows(database, now):
    """Latest sample per account window, or None when the database is unreadable."""
    try:
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            # The index starts with time_ms and lacks used_percent. Listing the
            # windows from it and then seeking each newest row avoids sorting
            # the whole history, which a window function or GROUP BY would do.
            return db.execute(
                """
                SELECT q.provider, q.account, q.kind,
                       q.used_percent, q.resets_ms, q.time_ms
                FROM (
                  SELECT DISTINCT provider, account, kind
                  FROM quota WHERE time_ms <= :now
                    AND (kind IN ('5h', '7d') OR
                         (provider = 'claude' AND kind IN ('7d-opus', '7d-sonnet')))
                    AND provider IN ('codex', 'claude')
                ) AS w JOIN quota AS q ON q.rowid = (
                  SELECT rowid FROM quota
                  WHERE time_ms <= :now AND provider = w.provider
                    AND account IS w.account AND kind = w.kind
                  ORDER BY time_ms DESC, rowid DESC LIMIT 1
                )
                ORDER BY q.provider, q.account, q.kind
                """,
                {"now": now},
            ).fetchall()
    except sqlite3.Error:
        return None


def quota_state(rows, now):
    """Say whether headroom is measured, outdated or missing, and when it returns."""
    if not rows:
        return {
            "quota_status": "unavailable",
            "quota_sample_age_seconds": None,
            "exhausted_until": {},
            "next_capacity": None,
        }
    age = max(0, now - max(row[5] for row in rows))
    accounts = defaultdict(lambda: defaultdict(list))
    for provider, account, kind, used, resets, sampled in rows:
        blocked = accounts[provider][account]
        if kind not in WINDOWS:
            continue
        if not usable_sample(used, resets, sampled, now):
            blocked.append(None)
        elif used >= 100:
            blocked.append(resets)
    returns = {}
    for provider, values in accounts.items():
        # An account is back once all its exhausted windows reset. One with
        # headroom, or unknown state, keeps the provider out of this list.
        if all(blocked and None not in blocked for blocked in values.values()):
            returns[provider] = min(max(blocked) for blocked in values.values())
    stamps = {
        provider: datetime.fromtimestamp(value / 1000, timezone.utc).isoformat(
            timespec="seconds"
        )
        for provider, value in sorted(returns.items())
    }
    first = min(returns, key=returns.get, default=None)
    return {
        "quota_status": "live" if age <= QUOTA_MAX_AGE_MS else "stale",
        "quota_sample_age_seconds": age // 1000,
        "exhausted_until": stamps,
        "next_capacity": {"provider": first, "at": stamps[first]} if first else None,
    }


def quota_snapshot(rows, now):
    """Report provider and model headroom using the best complete account."""
    grouped = defaultdict(dict)
    for provider, account, kind, used, resets, sampled in rows or []:
        windows = grouped[provider].setdefault(account, {})
        if usable_sample(used, resets, sampled, now):
            windows[kind] = 100 - used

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


def model_headroom(model, quota):
    for model_prefix in MODEL_WINDOWS:
        if model.startswith(model_prefix + "-") and model_prefix in quota:
            return quota[model_prefix]
    if model.startswith("claude-"):
        return quota.get("claude")
    if model in (SOL, LUNA, ASTRA):
        return quota.get("codex")
    return None


def available_advice(
    available, role, difficulty, retries, quota, preference_order=None
):
    role_fit = fit(role, difficulty, retries)
    preferred = preference_order or role_fit
    candidates = [m for m in preferred if m in role_fit and m in available]
    candidates.extend(m for m in role_fit if m in available and m not in candidates)
    for model in candidates:
        capacity = model_headroom(model, quota)
        if capacity is None or capacity > LOW_HEADROOM:
            note = (
                "quota unknown"
                if capacity is None
                else "paired quota windows leave headroom"
            )
            source = (
                "matched case evidence"
                if preference_order and model in preference_order
                else "role and difficulty preference"
            )
            return model, f"{source}, {note}"
    for model in candidates:
        if model_headroom(model, quota) > 0:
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
            data.get("suite"),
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
        (
            p
            for p in directory.glob("*/results.json")
            if not (p.parent / "exclude-from-routing").exists()
        ),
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


def case_run(data):
    matched = comparable_run(data)
    if matched is None:
        return None
    key, _ = matched
    cases, samples = key[2:4]
    if samples < MIN_CASE_SAMPLES:
        return None
    rows = data["rows"]
    retries = data.get("retries", [])
    if not isinstance(retries, list) or any(
        not isinstance(row, dict)
        or row.get("id") not in cases
        or not isinstance(row.get("sample"), int)
        or not 1 <= row["sample"] <= samples
        or not isinstance(row.get("usage") or {}, dict)
        for row in retries
    ):
        return None
    return key, rows, retries


def sum_observed(values):
    observed = [
        value for value in values if isinstance(value, (int, float)) and value >= 0
    ]
    return {
        "total": round(sum(observed), 2) if observed else None,
        "observations": len(observed),
    }


def benchmark_for_cases(directory, case_ids, candidates):
    if not case_ids:
        return {"status": "no case selected"}, []
    wanted = set(case_ids)
    if not candidates:
        return {"status": "no role-fit model in the live allowlist"}, []
    cohorts = defaultdict(dict)
    files = sorted(
        (
            p
            for p in directory.glob("*/results.json")
            if not (p.parent / "exclude-from-routing").exists()
        ),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    for result in files:
        try:
            data = json.loads(result.read_text())
            model = data.get("model")
            if model not in candidates:
                continue
            run = case_run(data)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
        if run is None:
            continue
        key, rows, retries = run
        if not wanted <= set(key[2]):
            continue
        cohorts[key].setdefault(model, (rows, retries))

    for key, runs in cohorts.items():
        if len(runs) < 2:
            continue
        summaries = {}
        for model, (rows, retries) in runs.items():
            selected = [row for row in rows if row["id"] in wanted]
            attempts = selected + [retry for retry in retries if retry["id"] in wanted]
            scores = [row["score"] for row in selected]
            per_case = {
                case: round(
                    mean(row["score"] for row in selected if row["id"] == case), 4
                )
                for case in sorted(wanted)
            }
            summaries[model] = {
                "samples_per_case": key[3],
                "mean_score": round(mean(scores), 4),
                "per_case_score": per_case,
                "attempts_including_retries": len(attempts),
                "seconds": sum_observed(row.get("seconds") for row in attempts),
                "input_tokens": sum_observed(
                    (row.get("usage") or {}).get("input") for row in attempts
                ),
                "output_tokens": sum_observed(
                    (row.get("usage") or {}).get("output") for row in attempts
                ),
            }
        ranked = sorted(
            summaries,
            key=lambda model: (
                -summaries[model]["mean_score"],
                summaries[model]["attempts_including_retries"],
                summaries[model]["seconds"]["observations"]
                < summaries[model]["attempts_including_retries"],
                summaries[model]["seconds"]["total"] or 0,
                candidates.index(model),
            ),
        )
        return {
            "status": "matched pinned successful case evidence",
            "cases": sorted(wanted),
            "minimum_samples_per_case": MIN_CASE_SAMPLES,
            "effort": key[4],
            "models": summaries,
        }, ranked
    return {
        "status": "insufficient matched pinned successful data; using role fallback",
        "cases": sorted(wanted),
        "minimum_samples_per_case": MIN_CASE_SAMPLES,
    }, []


def inferred_role(case_ids, case_directory):
    roles = set()
    for case_id in case_ids:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", case_id):
            continue
        try:
            category = json.loads(
                (case_directory / case_id / "task.json").read_text()
            ).get("category")
        except (OSError, ValueError, TypeError, AttributeError):
            continue
        if category in CATEGORY_ROLES:
            roles.add(CATEGORY_ROLES[category])
    if len(roles) == 1:
        return roles.pop(), "case category"
    if len(roles) > 1:
        return "implement", "mixed case categories; conservative implement fallback"
    return "implement", "default role; no known case category"


def worker_history(database, now):
    """Terminal and failed delegated runs of the last 14 days."""
    since = datetime.fromtimestamp(now / 1000, timezone.utc) - timedelta(days=14)
    try:
        with closing(
            sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=5)
        ) as db:
            total, failed = db.execute(
                """
                SELECT count(*), coalesce(sum(r.status = 'failed'), 0)
                FROM orchestration_v2_projection_subagents s
                JOIN orchestration_v2_projection_runs r
                  ON r.thread_id = s.child_thread_id
                WHERE s.started_at >= ?
                  AND r.status IN ('completed', 'failed', 'interrupted')
                """,
                (since.strftime("%Y-%m-%dT%H:%M:%S"),),
            ).fetchone()
    except sqlite3.Error:
        return None
    return {"runs": total, "failed": failed}


def split_advice(parts, dependent, shared_files, headroom, history):
    """Advise solo or swarm. The caller decides."""

    def solo(reason):
        return {"advice": "solo", "workers": 1, "reason": reason}

    if dependent or shared_files:
        return solo("the parts depend on each other or share files")
    if parts is None:
        return solo("number of independent parts not given")
    if parts < 2:
        return solo("there is only one part")
    if headroom is not None and headroom <= LOW_HEADROOM:
        return solo(f"quota is low: {headroom}% headroom observed for the model")
    workers = min(parts, MAX_WORKERS)
    notes = [f"{parts} independent parts"]
    if headroom is None:
        workers = min(workers, 2)
        notes.append("headroom unknown, so at most 2 workers")
    elif headroom <= SCARCE_HEADROOM:
        workers = min(workers, 2)
        notes.append(f"only {headroom}% headroom, so at most 2 workers")
    if history and history["runs"] >= MIN_WORKER_RUNS:
        rate = history["failed"] / history["runs"]
        notes.append(f"{history['failed']}/{history['runs']} recent worker runs failed")
        if rate >= HIGH_WORKER_FAILURE:
            workers = min(workers, 2)
    return {"advice": "swarm", "workers": workers, "reason": "; ".join(notes)}


def positive(value):
    count = int(value)
    if count < 1:
        raise argparse.ArgumentTypeError("expected at least one part")
    return count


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
        "--case",
        action="append",
        default=[],
        metavar="ID",
        help="evaluated case ID; repeat for a case set",
    )
    parser.add_argument(
        "--role",
        choices=("lookup", "implement", "review", "investigate", "design"),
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
        default=Path("/var/lib/broxy/broxy.db"),
    )
    parser.add_argument(
        "--parts", type=positive, help="number of independent parts of the task"
    )
    parser.add_argument(
        "--dependent", action="store_true", help="parts depend on each other"
    )
    parser.add_argument(
        "--shared-files", action="store_true", help="parts edit the same files"
    )
    parser.add_argument(
        "--t3-db", type=Path, default=Path.home() / ".t3/userdata/statev2.sqlite"
    )
    parser.add_argument(
        "--eval-dir",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "evals/agent-behaviour/var",
    )
    args = parser.parse_args()
    now = time.time_ns() // 1_000_000
    database = args.quota_db.expanduser().resolve()
    splitting = args.parts is not None or args.dependent or args.shared_files

    def split(model, quota, reason):
        if not splitting:
            return {}
        if model is None:
            return {"split": {"advice": "solo", "workers": 1, "reason": reason}}
        history = worker_history(args.t3_db.expanduser().resolve(), now)
        return {
            "split": split_advice(
                args.parts,
                args.dependent,
                args.shared_files,
                model_headroom(model, quota),
                history,
            )
        }

    if args.model is not None:
        extra = {}
        if splitting:
            rows = quota_rows(database, now)
            extra = {
                **quota_state(rows, now),
                **split(args.model, quota_snapshot(rows, now), "explicit selection"),
            }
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
                    **extra,
                },
                indent=2,
            )
        )
        return 0
    if not args.available:
        parser.error(
            "provide a live --available model allowlist or an explicit --model"
        )
    rows = quota_rows(database, now)
    quota = quota_snapshot(rows, now)
    role, role_source = (
        (args.role, "explicit role")
        if args.role
        else inferred_role(args.case, args.eval_dir.expanduser().parent / "cases")
    )
    role_candidates = [
        model
        for model in fit(role, args.difficulty, args.retries)
        if model in args.available
    ]
    case_evidence, preferred = benchmark_for_cases(
        args.eval_dir.expanduser(), args.case, role_candidates
    )
    model, reason = available_advice(
        set(args.available), role, args.difficulty, args.retries, quota, preferred
    )
    print(
        json.dumps(
            {
                "model": model,
                "reason": reason,
                "role": role,
                "role_source": role_source,
                **quota_state(rows, now),
                **split(model, quota, reason),
                "provider_headroom_percent": {
                    p: quota.get(p) for p in ("codex", "claude")
                },
                "model_headroom_percent": {
                    name: quota[name] for name in MODEL_WINDOWS if name in quota
                },
                "case_benchmark": case_evidence,
                "benchmark": benchmark_snapshot(args.eval_dir.expanduser())
                if not args.case
                else None,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
