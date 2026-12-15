"""Advance a gate's cursor only once Hermes has handled its findings."""

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import NamedTemporaryFile


def load(path: Path) -> dict | None:
    """None means wait for an in-flight check or its queued delivery."""
    if not path.exists():
        return {}
    data = json.loads(path.read_text())
    if "execution_id" not in data:
        return data
    outcome = delivery(path.parent, data["execution_id"])
    if outcome is None:
        return None
    return data["after"] if outcome in ("delivered", "suppressed") else data["before"]


def delivery(cron: Path, execution_id: str) -> str | None:
    ledger = cron / "executions.db"
    with closing(
        sqlite3.connect(f"{ledger.resolve().as_uri()}?mode=ro", uri=True)
    ) as db:
        row = db.execute(
            "SELECT status,delivery_outcome FROM executions WHERE id=?",
            (execution_id,),
        ).fetchone()
    if row and (row[0] in ("running", "claimed") or row[1] == "queued"):
        return None
    # A failed run can still have delivered its error report.
    if row and row[0] == "completed" and row[1]:
        return row[1]
    return "failed"


def save(path: Path, before: dict, after: dict, *, wake: bool):
    execution = os.environ.get("CIEL_CRON_EXECUTION_ID")
    data = after
    if wake and execution:
        data = {"execution_id": execution, "before": before, "after": after}
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        tmp.write(json.dumps(data))
    Path(tmp.name).replace(path)
