"""Ciel's own durable records: T3 work, approval requests, commitments, demonstrations.

Kanban, cron and background delegations keep their own stores; the timeline reads
those in place. Only what Hermes does not record lives here, in one SQLite file.
"""

import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS t3_work (
  ref TEXT PRIMARY KEY, title TEXT, status TEXT NOT NULL, link TEXT,
  session_id TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL, result TEXT
);
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY, tool TEXT NOT NULL, digest TEXT NOT NULL, summary TEXT NOT NULL,
  requester TEXT NOT NULL, session_id TEXT, state TEXT NOT NULL,
  created_at REAL NOT NULL, expires_at REAL NOT NULL, decided_by TEXT, decided_at REAL,
  consumed_at REAL
);
CREATE INDEX IF NOT EXISTS approvals_digest ON approvals(digest, state);
CREATE TABLE IF NOT EXISTS commitments (
  id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, due TEXT, source TEXT,
  done INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS task_edits (
  id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, project_id TEXT NOT NULL,
  version TEXT NOT NULL, restore TEXT NOT NULL, created_at REAL NOT NULL, undone_at REAL
);
CREATE TABLE IF NOT EXISTS task_reports (
  edit_id INTEGER PRIMARY KEY, summary TEXT NOT NULL, attempt TEXT
);
-- Threads and tasks Ciel started within the routine T3 boundary (routine.py).
CREATE TABLE IF NOT EXISTS t3_scope (
  ref TEXT PRIMARY KEY, tool TEXT NOT NULL, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS routine_launches (at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS demos (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, state TEXT NOT NULL, started_at REAL NOT NULL,
  stopped_at REAL, trace TEXT, draft_path TEXT
);
"""


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        # executescript manages its own transaction.
        conn = sqlite3.connect(path, timeout=10)
        try:
            conn.executescript(SCHEMA)
            # The reply prompt's Matrix event, room and session (approvals.py).
            have = {r[1] for r in conn.execute("PRAGMA table_info(approvals)")}
            for column in ("prompt_event", "prompt_room", "prompt_session"):
                if column not in have:
                    conn.execute(f"ALTER TABLE approvals ADD COLUMN {column} TEXT")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS approvals_prompt ON approvals(prompt_event)"
            )
            conn.commit()
        finally:
            conn.close()

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def rows(self, sql: str, *args) -> list[dict]:
        with self.db() as db:
            return [dict(r) for r in db.execute(sql, args)]

    # {{{ T3 work

    def add_scope(self, refs, tool):
        with self.db() as db:
            db.executemany(
                "INSERT OR IGNORE INTO t3_scope(ref,tool,created_at) VALUES(?,?,?)",
                [(ref, tool, time.time()) for ref in refs],
            )

    def take_launch(self, now: float, limit: int) -> bool:
        """Count one routine launch unless `limit` were already made this hour."""
        if type(limit) is not int or limit < 1:
            return False
        with self.db() as db:
            db.execute("DELETE FROM routine_launches WHERE at < ?", (now - 3600,))
            if (
                db.execute("SELECT count(*) FROM routine_launches").fetchone()[0]
                >= limit
            ):
                return False
            db.execute("INSERT INTO routine_launches(at) VALUES(?)", (now,))
            return True

    def in_scope(self, ref) -> bool:
        if not isinstance(ref, str) or not ref:
            return False
        with self.db() as db:
            return (
                db.execute("SELECT 1 FROM t3_scope WHERE ref=?", (ref,)).fetchone()
                is not None
            )

    def upsert_t3(
        self, ref, status, title=None, link=None, session_id=None, result=None
    ):
        now = time.time()
        with self.db() as db:
            db.execute(
                """INSERT INTO t3_work(ref,title,status,link,session_id,created_at,updated_at,result)
                   VALUES(?,?,?,?,?,?,?,?)
                   ON CONFLICT(ref) DO UPDATE SET status=excluded.status,
                     title=COALESCE(excluded.title,title), link=COALESCE(excluded.link,link),
                     result=COALESCE(excluded.result,result), updated_at=excluded.updated_at""",
                (ref, title, status, link, session_id, now, now, result),
            )

    # }}}

    def record_edit(self, task, restore, report=None):
        with self.db() as db:
            edit_id = db.execute(
                "INSERT INTO task_edits(task_id,project_id,version,restore,created_at) VALUES(?,?,?,?,?)",
                (
                    task["id"],
                    task["project_id"],
                    task["updated_at"],
                    json.dumps(restore),
                    time.time(),
                ),
            ).lastrowid

            if report:
                db.execute(
                    "INSERT INTO task_reports(edit_id,summary) VALUES(?,?)",
                    (edit_id, report),
                )
            return edit_id

    def mark_undone(self, edit_id):
        with self.db() as db:
            db.execute("DELETE FROM task_reports WHERE edit_id=?", (edit_id,))
            db.execute(
                "UPDATE task_edits SET undone_at=? WHERE id=?", (time.time(), edit_id)
            )

    # {{{ Commitments

    def add_commitment(self, title: str, due: str | None, source: str | None) -> int:
        with self.db() as db:
            existing = db.execute(
                "SELECT id FROM commitments WHERE done=0 AND title=? AND due IS ? AND source IS ?",
                (title, due, source),
            ).fetchone()
            if existing:
                return existing["id"]
            cur = db.execute(
                "INSERT INTO commitments(title,due,source,created_at) VALUES(?,?,?,?)",
                (title, due, source, time.time()),
            )
            return cur.lastrowid

    def set_done(self, cid: int, done: bool) -> bool:
        with self.db() as db:
            return (
                db.execute(
                    "UPDATE commitments SET done=? WHERE id=?", (done, cid)
                ).rowcount
                == 1
            )

    def export_commitments(self, target: Path) -> None:
        """The cross-check cron script reads open commitments from this file."""
        items = [
            {
                "ref": f"commitment:{r['id']}",
                "title": r["title"],
                "due": r["due"],
                "done": False,
            }
            for r in self.rows("SELECT * FROM commitments WHERE done=0")
        ]
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(items))
        tmp.replace(target)

    # }}}
