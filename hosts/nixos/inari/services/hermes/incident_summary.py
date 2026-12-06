"""Read a sanitized summary of a known Hermes cron failure from its execution ledger."""

import argparse
import json
import re
import socket
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

SIGNATURE = re.compile(
    r"GatewayUnavailableError: Gateway inaccessible: unsafe_control_permissions(?: \([^()\n]*\))?"
)
# A burst ends five minutes after its first matching failure.
WINDOW = timedelta(minutes=5)


def read_incidents(path, host):
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.create_function(
            "known_error",
            1,
            lambda value: int(
                isinstance(value, str) and bool(SIGNATURE.fullmatch(value))
            ),
        )
        rows = db.execute(
            "SELECT id, job_id, status, finished_at, known_error(error) FROM executions "
            "WHERE status IN ('failed', 'completed') AND finished_at IS NOT NULL"
        ).fetchall()
    events = []
    for run_id, job_id, status, finished, matched in rows:
        if (
            not all(
                isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9._-]{1,128}", value)
                for value in (run_id, job_id)
            )
            or not finished
        ):
            continue
        try:
            when = datetime.fromisoformat(finished)
            if when.utcoffset() is None:
                continue
        except (ValueError, TypeError):
            continue
        kind = status
        if status == "failed" and matched:
            kind = "matched"
        events.append((when, run_id, job_id, kind))
    events.sort()
    failures = [event for event in events if event[3] == "matched"]
    groups = []
    while failures:
        first = failures.pop(0)
        burst = [first]
        while failures and failures[0][0] - first[0] <= WINDOW:
            burst.append(failures.pop(0))
        if len({event[2] for event in burst}) < 2:
            continue
        jobs = []
        for job_id in sorted({event[2] for event in burst}):
            runs = [event for event in burst if event[2] == job_id]
            recovered = []
            for run in runs:
                later = next(
                    (e for e in events if e[2] == job_id and e[0] > run[0]), None
                )
                if later and later[3] == "completed" and later not in recovered:
                    recovered.append(later)
            jobs.append(
                {
                    "job_id": job_id,
                    "failures": [
                        {"run_id": e[1], "at": e[0].isoformat()} for e in runs
                    ],
                    "recoveries": [
                        {"run_id": e[1], "at": e[0].isoformat()} for e in recovered
                    ],
                }
            )
        groups.append(
            {"host": host.lower(), "error": "unsafe_control_permissions", "jobs": jobs}
        )
    return groups


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database", default="/var/lib/hermes/.hermes/cron/executions.db"
    )
    args = parser.parse_args()
    print(json.dumps(read_incidents(args.database, socket.gethostname()), indent=2))
