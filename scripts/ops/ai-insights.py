"""Export a local T3 Usage snapshot. Only public model IDs and aggregates leave the readers."""

import argparse
import hashlib
import json
import os
import re
import runpy
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def summarize(run):
    model = run["model"]
    if not re.fullmatch(r"(?:gpt-|claude-)[a-z0-9.-]{1,60}", model):
        model = "other"
    rows = run["rows"]
    retries = run.get("retries", [])
    attempts = [
        r for r in rows if not r.get("error", "").startswith("not run:")
    ] + retries
    scores = [
        r["score"]
        for r in rows
        if not r.get("error")
        and not r.get("timedOut")
        and isinstance(r.get("score"), (int, float))
    ]
    passed = scores.count(1)

    def cost(values, precision=1):
        if passed and all(isinstance(v, (int, float)) and v >= 0 for v in values):
            return (
                round(sum(values) / passed, precision)
                if precision
                else round(sum(values) / passed)
            )
        return None

    # Group only pinned, complete trials with matching cases, samples and memory.
    commits = run.get("commits") or {}
    cohort = "unmatched"
    if (
        commits.get("ref")
        and commits.get("skills-ref")
        and run.get("case")
        and run.get("samples")
    ):
        cases = sorted(run["case"].split(","))
        count = int(run["samples"])
        keys = {(r["id"], r["sample"]) for r in rows}
        if (
            len(keys) == len(rows) == count * len(cases)
            and all(i in cases and 1 <= j <= count for i, j in keys)
            and len(scores) == len(rows)
        ):
            config = [
                commits,
                cases,
                count,
                bool(run.get("no-memory")),
                run.get("suite"),
            ]
            cohort = hashlib.sha256(
                json.dumps(config, sort_keys=True).encode()
            ).hexdigest()[:8]
    effort = run.get("effort")
    return {
        "model": f"{model} · {cohort}",
        "effort": effort
        if effort in ("none", "minimal", "low", "medium", "high", "xhigh", "max")
        else "unknown",
        "score": round(sum(scores) / len(scores), 4) if scores else None,
        "trials": len(rows),
        "errors": len(rows) - len(scores),
        "seconds": cost([r.get("seconds") for r in attempts]),
        "tokens": cost(
            [
                (r.get("usage") or {}).get(k)
                for r in attempts
                for k in ("input", "output")
            ],
            0,
        ),
    }


def enrich(report, results, ledger):
    runs = []
    comparisons = []
    skipped = retries = 0
    for path in sorted(
        results.glob("*/results.json"), key=lambda p: p.stat().st_mtime, reverse=True
    ):
        try:
            run = json.loads(path.read_text())
            runs.append(summarize(run))
            comparison = run.get("comparison")
            if isinstance(comparison, dict) and isinstance(
                comparison.get("alerts"), list
            ):
                comparisons.append(len(comparison["alerts"]))
            retries += len(run.get("retries", []))
        except (ValueError, KeyError, TypeError, OSError, AttributeError):
            skipped += 1
    report["runs"] = runs

    def metric(label, value, note):
        report["metrics"].append(
            {"label": label, "value": value, "unit": "", "note": note}
        )

    metric(
        "Benchmark regression alerts",
        sum(comparisons) if comparisons else None,
        "Flagged cases in comparable saved runs. Unavailable until a matched baseline exists.",
    )
    metric(
        "Recorded benchmark retries",
        retries,
        "All saved runs. Earlier harness versions omitted retries. Compare only matching group IDs.",
    )
    if skipped:
        metric("Unreadable runs", skipped, "Excluded from benchmark rows.")
    tasks = json.loads(ledger.read_text()) if ledger.exists() else {}
    if tasks:
        outstanding = runpy.run_path(str(Path(__file__).with_name("ai-task.py")))[
            "outstanding"
        ]
        checks = unfinished = 0
        for task in tasks.values():
            pending = outstanding({"requirements": [], **task})
            checks += sum(
                event["kind"] in {"pending", "failed-check"}
                and f"event-{index}" in pending
                for index, event in enumerate(task["events"], 1)
            )
            if task["status"] == "finished" and (pending or task.get("workers")):
                unfinished += 1
        for item in report["metrics"]:
            if item["label"] == "Unresolved checks":
                item.update(
                    value=checks, note="Pending or failed checks in manual checkpoints."
                )
            elif item["label"] == "Premature completion candidates":
                item.update(
                    value=unfinished,
                    unit="tasks",
                    note="Finished manual checkpoints with outstanding work.",
                )
    reviews = [r["outcome"] for t in tasks.values() for r in t["reviews"]]
    metric("Review decisions", len(reviews), "All time, manually recorded in ai-task.")
    metric(
        "False positives",
        reviews.count("false-positive"),
        "Adjudicated findings only. Unreviewed claims are excluded.",
    )
    completed = [t for t in tasks.values() if t["status"] == "finished"]
    metric(
        "Finished without recorded corrections",
        sum(not any(e["kind"] == "correction" for e in t["events"]) for t in completed)
        if completed
        else None,
        f"Across {len(completed)} finished local tasks. Manual checkpoints only.",
    )
    return report


def publish(report, directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = directory / "insights.json"
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as out:
        json.dump(report, out, allow_nan=False)
    os.replace(out.name, target)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument(
        "--results",
        type=Path,
        default=Path(__file__).resolve().parents[2] / "evals/agent-behaviour/var",
    )
    parser.add_argument(
        "--json", action="store_true", help="Print instead of writing a snapshot"
    )
    args = parser.parse_args()
    state = (
        Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "yomi"
    )
    if not state.is_absolute() or not 1 <= args.days <= 365:
        parser.error("Use an absolute state directory and 1–365 days")
    feedback = Path(__file__).with_name("ai-feedback.py")
    report = json.loads(
        subprocess.check_output(
            [sys.executable, str(feedback), "--days", str(args.days)]
        )
    )
    snapshot = {
        "version": 1,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "days": args.days,
        "metrics": report["metrics"],
        "corrections": report["corrections"],
    }
    enrich(snapshot, args.results, state / "ai-tasks/tasks.json")
    print(
        json.dumps(snapshot, allow_nan=False) if args.json else publish(snapshot, state)
    )


if __name__ == "__main__":
    main()
