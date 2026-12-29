"""Start the Glooko sync only when one is due.

The timer fires every five minutes, a sync is due once a day. Importing the web
application just to print "not due" cost 0.4 CPU seconds per run and up to
six on a busy host, so this entry point needs only the standard library.
"""

import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path


def idle_status(state, now, refresh=False):
    """Why an unattended sync must not run now, or None when it is due."""
    refreshable = (
        refresh
        and state.get("success")
        and state.get("success") == state.get("attempt")
        and not state.get("error")
    )
    if now < state.get("next_attempt", 0) and not refreshable:
        return "not due"
    if state.get("error_code") == "authentication_required":
        return "authentication required"
    return None


def stored_idle_status(root, now):
    """Read-only check; sync() repeats it under its lock before any login."""
    if not (root / "glooko-credentials.json").exists():
        return "not configured"
    uri = (root / "journal.sqlite").resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=30)) as db:
            row = db.execute("SELECT value FROM state WHERE key='glooko'").fetchone()
        return idle_status(json.loads(row[0]) if row else {}, now)
    except (sqlite3.Error, ValueError):
        # Let the full sync create, recover or report the stored state.
        return None


def main():
    root = Path(os.environ.get("STATE_DIRECTORY", "/var/lib/diabetes"))
    status = stored_idle_status(root, int(time.time()))
    if status:
        print(status)
        return
    app = str(Path(__file__).with_name("app.py"))
    os.execv(sys.executable, [sys.executable, app, "sync-glooko"])


if __name__ == "__main__":
    main()
