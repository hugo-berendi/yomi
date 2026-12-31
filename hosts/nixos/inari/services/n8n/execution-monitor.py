#!/usr/bin/env python3
"""Report active n8n workflow execution failures without reading payloads."""

import argparse
import contextlib
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

FAILED = {"error", "crashed"}
# How long a failed run of a workflow that keeps no successful runs is
# reported. The router remembers an event for seven days after its last
# report, so a shorter window can never page the same run twice.
FAILURE_WINDOW = timedelta(days=1)


def collect_events(database, editor_url, now=None):
    """Return one generic failure or recovery event per workflow.

    A workflow deactivated after a failure gets a recovery event, so its alert
    closes instead of repeating every day.
    """
    cutoff = (now or utcnow()) - FAILURE_WINDOW
    uri = f"file:{database}?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=5) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            """SELECT w.id AS workflow_id, w.name AS workflow_name, w.active,
                      e.status, e.mode, e.id AS execution_id,
                      CASE WHEN json_valid(w.settings)
                        THEN json_extract(w.settings, '$.saveDataSuccessExecution')
                      END = 'none' AS drops_success,
                      julianday(e.stoppedAt) >= julianday(?) AS recent
               FROM workflow_entity AS w
               JOIN execution_entity AS e ON e.workflowId = w.id
               WHERE e.deletedAt IS NULL
                 AND e.stoppedAt IS NOT NULL AND e.status IN ('success', 'error', 'crashed')
                 AND e.mode NOT IN ('manual', 'error')
                 AND e.id = (
                   SELECT MAX(e2.id) FROM execution_entity AS e2
                   WHERE e2.workflowId = w.id AND e2.deletedAt IS NULL
                     AND e2.stoppedAt IS NOT NULL AND e2.status IN ('success', 'error', 'crashed')
                     AND e2.mode NOT IN ('manual', 'error')
                 )""",
            (cutoff.strftime("%Y-%m-%d %H:%M:%S"),),
        ).fetchall()
    events = []
    for row in rows:
        failed = row["status"] in FAILED
        name = row["workflow_name"] or "Workflow"
        link = f"{editor_url.rstrip('/')}/workflow/{row['workflow_id']}"
        base = {"source": "automation", "host": "inari", "service": "n8n"}
        if row["active"] and row["drops_success"]:
            # n8n 2.39 stores no successful run for these, so the newest stored
            # run is the last failure however long ago it was. Close any state
            # alert and report each recent failed run once, as an event.
            events.append(
                {
                    **base,
                    "severity": "warning",
                    "title": f"n8n workflow failed: {name}",
                    "message": f"n8n keeps no successful runs of {name}, so its failures are now reported per run.",
                    "fingerprint": f"workflow:{row['workflow_id']}",
                    "resolved": True,
                }
            )
            if failed and row["recent"]:
                events.append(
                    {
                        **base,
                        "severity": "warning",
                        "title": f"n8n workflow failed: {name}",
                        "message": f"A run of the scheduled workflow {name} failed. Review it in n8n: {link}/executions/{row['execution_id']}",
                        "fingerprint": f"workflow:{row['workflow_id']}:execution:{row['execution_id']}",
                        "event": True,
                        "resolved": False,
                    }
                )
            continue
        if not row["active"]:
            if not failed:
                continue
            failed = False
            outcome = ("deactivated", "was deactivated after a failure")
        elif failed:
            outcome = ("failed", "failed")
        else:
            outcome = ("recovered", "completed successfully after a failure")
        events.append(
            {
                **base,
                "severity": "warning",
                "title": f"n8n workflow {outcome[0]}: {name}",
                "message": f"The scheduled workflow {name} {outcome[1]}. Review its execution in n8n: {link}",
                "fingerprint": f"workflow:{row['workflow_id']}",
                "resolved": not failed,
            }
        )
    return events


def post_event(url, event):
    request = Request(
        url,
        data=json.dumps(event).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=10) as response:
        if response.status >= 300:
            raise RuntimeError("alert router rejected event")


def utcnow():
    return datetime.now(timezone.utc)


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(value))
    os.replace(temp, path)


def read_state(path):
    try:
        with open(path) as handle:
            return json.load(handle)
    except FileNotFoundError:
        return {}


# The timer fires every 5 minutes and an n8n restart (imports run in
# ExecStartPre) takes several minutes, so a single failed run is routine.
# Three in a row is a real outage.
FAILURES_BEFORE_ALERT = 3


UNAVAILABLE = {
    "source": "automation",
    "severity": "warning",
    "title": "n8n execution monitor cannot check workflows",
    "message": "The n8n execution monitor could not read its database.",
    "fingerprint": "monitor:unavailable",
}


def handle_unavailable(path, webhook):
    """Tell the router after three failed runs. The watchdog reports a dead router."""
    state = read_state(path)
    state["failures"] = state.get("failures", 0) + 1
    # Persist the count first so a failing post does not reset the streak.
    atomic_json(path, state)
    if state["failures"] >= FAILURES_BEFORE_ALERT:
        post_event(webhook, {**UNAVAILABLE, "resolved": False})
        atomic_json(path, {**state, "routed": True})


def handle_recovery(path, webhook):
    if read_state(path).get("routed"):
        post_event(webhook, {**UNAVAILABLE, "resolved": True})
    Path(path).unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", required=True)
    parser.add_argument(
        "--webhook",
        default=os.environ.get("ALERT_WEBHOOK_URL"),
        required=not os.environ.get("ALERT_WEBHOOK_URL"),
    )
    parser.add_argument("--editor-url", required=True)
    parser.add_argument("--state", required=True)
    args = parser.parse_args(argv)
    now = utcnow()
    try:
        events = collect_events(args.database, args.editor_url, now)
        post_event(
            args.webhook,
            {
                "source": "automation",
                "severity": "warning",
                "title": "Execution monitor heartbeat",
                "message": "The n8n execution monitor completed a database check.",
                "fingerprint": "monitor:heartbeat",
                "resolved": True,
            },
        )
        for event in events:
            post_event(args.webhook, event)
        handle_recovery(args.state, args.webhook)
    except (OSError, sqlite3.Error, URLError, RuntimeError, KeyError, ValueError):
        with contextlib.suppress(OSError, URLError, RuntimeError, KeyError, ValueError):
            handle_unavailable(args.state, args.webhook)
        print("n8n execution monitor failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
