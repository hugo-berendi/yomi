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
from collections import Counter
from datetime import datetime, timedelta, timezone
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


def in_period(value, start, end):
    if not isinstance(value, str):
        return False
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return when.tzinfo is not None and start <= when < end


def enrich(report, results, ledger, until=None):
    until = until or datetime.now(timezone.utc)
    start = until - timedelta(days=report.get("days", 7))
    runs = []
    comparisons = []
    recent_comparisons = []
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
                if in_period(run.get("at"), start, until):
                    recent_comparisons.append(len(comparison["alerts"]))
            retries += len(run.get("retries", []))
        except (ValueError, KeyError, TypeError, OSError, AttributeError):
            skipped += 1
    report["runs"] = runs
    report["recentBenchmarks"] = {
        "comparisons": len(recent_comparisons),
        "alerts": sum(recent_comparisons) if recent_comparisons else None,
    }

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
            events = task["events"]
            finished = task["status"] == "finished"
            # Legacy finish accepted free-form progress without explicit
            # resolution. A failed-check or resolution identifies the newer
            # format, where the outstanding IDs are meaningful.
            if finished and not any(
                event["kind"] in {"failed-check", "resolved"} for event in events
            ):
                pending = {}
            checks += sum(
                event["kind"] in {"pending", "failed-check"}
                and f"event-{index}" in pending
                for index, event in enumerate(events, 1)
            )
            if finished and (pending or task.get("workers")):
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
                    note="Finished checkpoints with structured outstanding evidence or active worker reservations. Legacy free-form progress is excluded.",
                )
    reviews = [r["outcome"] for t in tasks.values() for r in t["reviews"]]
    recent_reviews = Counter(
        review["outcome"]
        for task in tasks.values()
        for review in task["reviews"]
        if in_period(review.get("at"), start, until)
    )
    report["recentReviews"] = {
        outcome: recent_reviews[outcome]
        for outcome in ("accepted", "rejected", "false-positive")
    }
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


def proposals(report):
    metrics = {entry["label"]: entry["value"] for entry in report["metrics"]}
    history = report.get("history", {})
    current = history.get("current") or {}
    prior = history.get("prior") or {}
    errors = current.get("errors", {})
    actions = []
    if alerts := report["recentBenchmarks"]["alerts"]:
        actions.append(
            {
                "signal": f"{alerts} matched benchmark alerts",
                "trial": "Replay the flagged cases with the same baseline, grader and sample count.",
                "check": "Check whether the same cases are flagged again before changing routing.",
            }
        )
    if current.get("continuationNudges", 0) >= 2:
        actions.append(
            {
                "signal": f"{current['continuationNudges']} continuation nudge candidates",
                "trial": "For one comparable week, resolve each open check or job with evidence before finishing.",
                "check": "Compare nudges per 100 terminal runs, alongside attribution coverage.",
            }
        )
    recurring = [
        (category, count)
        for category, count in errors.items()
        if category != "unknown"
        and count["runs"] >= 2
        and prior.get("errors", {}).get(category, {}).get("runs", 0) >= 2
    ]
    if recurring:
        category, count = max(recurring, key=lambda item: item[1]["runs"])
        trials = {
            "usage_limit": "Check account headroom before dispatching workers for comparable tasks.",
            "transport_error": "Replay a matched short run and check provider logs for transport failures.",
            "provider_error": "Replay a matched short run and check provider logs for the recurring error.",
            "validation_error": "Replay one representative failure and test the input validation fix.",
        }
        actions.append(
            {
                "signal": f"{category} on {count['runs']} current runs and multiple prior runs",
                "trial": trials[category],
                "check": "Compare affected runs per 100 terminal runs on the same route.",
            }
        )
    if (retries := metrics.get("Tool retries", 0)) and retries >= 3:
        actions.append(
            {
                "signal": f"{retries} repeated calls after a failure",
                "trial": "Inspect the first failure locally before retrying an unchanged call.",
                "check": "Compare retry counts and failed calls over the next equal window.",
            }
        )
    if report["recentReviews"]["false-positive"] >= 2:
        actions.append(
            {
                "signal": "Multiple adjudicated review false positives",
                "trial": "Ask reviewers to tie each finding to a pinned requirement and reproducible evidence.",
                "check": "Compare adjudicated false positives and rejection counts over the next equal window.",
            }
        )
    return actions[:3]


OUTCOMES = ("accepted", "corrected", "nudged", "reopened", "failed", "unknown")


def render(report):
    def show(value):
        return "unavailable" if value is None else str(value)

    metrics = {entry["label"]: entry["value"] for entry in report["metrics"]}
    lines = [
        f"Private T3 weekly report · {report['generatedAt'][:10]} · {report['days']} days"
    ]
    history = report["history"]["current"]
    previous = report["history"]["prior"]
    if history is not None:
        for mode, counts in history["byMode"].items():
            lines.append(
                f"{mode}: {counts['completed']}/{counts['runs']} completed, "
                f"{counts['failed']} failed, {counts['interrupted']} interrupted, "
                f"{counts['cancelled']} cancelled."
            )
        if history["byModel"]:
            models = sorted(history["byModel"], key=lambda row: -row["runs"])[:6]
            lines.append(
                "Most observed selected models (completed/terminal) · "
                + ", ".join(
                    f"{row['model']} {row['mode']} {row['completed']}/{row['runs']}"
                    for row in models
                )
                + "."
            )
        lines.append(
            f"Continuation candidates · {history['continuationNudges']} current / "
            f"{show(previous['continuationNudges'] if previous else None)} prior; "
            f"{history['attributedNudges']} linked to current runs."
        )
        if history["errors"]:
            lines.append(
                "Error events · "
                + ", ".join(
                    f"{category} {counts['events']} ({counts['runs']} linked runs)"
                    for category, counts in history["errors"].items()
                )
                + "."
            )
    else:
        lines.append("Run attribution unavailable in this projection.")
    outcomes = report.get("outcomes")
    if outcomes:

        def tally(row):
            return ", ".join(f"{row[key]} {key}" for key in OUTCOMES)

        lines.append(
            f"Request outcomes (next user message) · {outcomes['requests']} requests: "
            f"{tally(outcomes)}. {outcomes['unknownWithoutFollowUp']} of the unknown "
            "have no follow-up yet."
        )
        lines.extend(
            f"Outcomes {mode} ({row['requests']}): {tally(row)}."
            for mode, row in outcomes["byMode"].items()
        )
        lines.extend(
            f"Outcomes {row['model']} {row['mode']} ({row['requests']}): {tally(row)}."
            for row in sorted(outcomes["byModel"], key=lambda r: -r["requests"])[:6]
        )
    else:
        lines.append("Request outcomes unavailable in this projection.")
    lines.extend(
        [
            "Tool activity · "
            + ", ".join(
                f"{show(metrics.get(label))} {label.lower()}"
                for label in (
                    "Tool failures",
                    "Tool retries",
                    "Repeated reads",
                    "Repeated worker briefs",
                )
            )
            + ".",
            "Manual review decisions · "
            + ", ".join(
                f"{count} {key}" for key, count in report["recentReviews"].items()
            )
            + ".",
            f"Benchmark alerts · {show(report['recentBenchmarks']['alerts'])} "
            f"across {report['recentBenchmarks']['comparisons']} matched comparisons.",
        ]
    )
    if report["proposals"]:
        lines.append("")
        lines.extend(
            f"- {item['signal']}. {item['trial']} {item['check']}"
            for item in report["proposals"]
        )
    return "\n".join(lines) + "\n"


def write_private(target, content):
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=target.parent, delete=False
    ) as out:
        temporary = Path(out.name)
        try:
            out.write(content)
            out.close()
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


def publish(report, directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = directory / "insights.json"
    write_private(target, json.dumps(report, allow_nan=False))
    if "generatedAt" in report:
        write_private(directory / "insights.txt", render(report))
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
        "--database", type=Path, help="Override the local T3 database path"
    )
    output = parser.add_mutually_exclusive_group()
    output.add_argument(
        "--json", action="store_true", help="Print instead of writing a snapshot"
    )
    output.add_argument(
        "--text", action="store_true", help="Print the short weekly report"
    )
    args = parser.parse_args()
    state = (
        Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "yomi"
    )
    if not state.is_absolute() or not 1 <= args.days <= 365:
        parser.error("Use an absolute state directory and 1–365 days")
    feedback = Path(__file__).with_name("ai-feedback.py")
    command = [sys.executable, "-I", "-B", str(feedback), "--days", str(args.days)]
    if args.database is not None:
        command.extend(["--database", str(args.database)])
    publishing = not (args.json or args.text)
    if publishing:
        command.append("--candidates")
    until = datetime.now(timezone.utc)
    report = json.loads(subprocess.check_output(command))
    snapshot = {
        "version": 1,
        "generatedAt": until.isoformat(),
        "days": args.days,
        "metrics": report["metrics"],
        "corrections": report["corrections"],
        "history": report["history"],
        "outcomes": report["outcomes"],
    }
    enrich(snapshot, args.results, state / "ai-tasks/tasks.json", until)
    snapshot["proposals"] = proposals(snapshot)
    if args.text:
        print(render(snapshot), end="")
    elif args.json:
        print(json.dumps(snapshot, allow_nan=False))
    else:
        print(publish(snapshot, state))
        write_private(
            state / "correction-candidates.json",
            json.dumps(
                {
                    "generatedAt": snapshot["generatedAt"],
                    "days": args.days,
                    "recurring": report["candidates"],
                }
            ),
        )


if __name__ == "__main__":
    main()
