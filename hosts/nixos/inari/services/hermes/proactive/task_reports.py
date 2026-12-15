"""Deliver scheduled private Todoist edits independently of the model's reply."""

import os
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).parent))
from checkpoint import delivery  # noqa: E402


def report(home, attempt, now):
    path = home / "ciel" / "ciel.db"
    if not attempt or not path.exists() or not 8 <= now.hour < 22:
        return ""
    lines = []
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute(
            "SELECT edit_id, summary, attempt FROM task_reports ORDER BY edit_id LIMIT 8"
        ).fetchall()
        for edit_id, summary, previous in rows:
            if previous:
                outcome = delivery(home / "cron", previous)
                if outcome is None:
                    continue
                if outcome == "delivered":
                    db.execute("DELETE FROM task_reports WHERE edit_id=?", (edit_id,))
                    continue
            db.execute(
                "UPDATE task_reports SET attempt=? WHERE edit_id=?", (attempt, edit_id)
            )
            lines.append(f"{summary}\n/task-undo {edit_id}")
    return "In Todoist geändert\n\n" + "\n\n".join(lines) if lines else ""


if __name__ == "__main__":
    print(
        report(
            Path(os.environ["HERMES_HOME"]),
            os.environ.get("CIEL_CRON_EXECUTION_ID"),
            datetime.now(ZoneInfo("Europe/Berlin")),
        )
    )
