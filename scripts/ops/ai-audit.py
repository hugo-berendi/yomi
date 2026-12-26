"""Summarize recent, locally recorded T3 activity without exporting conversation data."""

import argparse
import json
import os
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Match direct feedback. A match can still be quoted, expected or unrelated to a defect.
CORRECTIONS = {
    "resume_after_interruption": (
        r"^(?:continue where you left off|mach da weiter,? wo du aufgehört hast)\b"
    ),
    "continue_work": (
        r"^(?:keep going|continue|please continue|mach weiter|weitermachen|weiter)[.!\s]*$"
    ),
    "wrong_target": (
        r"^(?:wrong (?:repo|host|machine|branch|project)|"
        r"(?:falsch(?:es?|er)) (?:repo|host|rechner|projekt|branch))\b"
    ),
    "requested_action_missed": (
        r"^(?:(?:i (?:asked|told) you|ich (?:hab(?:e)?|hatte) (?:dir )?gesagt)\b|"
        r"du soll(?:te)?st\b|you (?:still )?(?:didn['’]t|haven['’]t)\b)"
    ),
    "reported_problem_persists": (
        r"^(?:(?:it |this )?still (?:fails|broken|doesn['’]t work)|"
        r"(?:geht|funktioniert|klappt) (?:immer )?noch nicht)\b"
    ),
    "confirmation_friction": (
        r"^(?:(?:why (?:are|do) you (?:asking|ask))|"
        r"(?:warum|wieso) fragst du)\b"
    ),
}

# Fixed names avoid printing arbitrary identifiers from tool metadata.
OPENCODE_SERVERS = (
    "Astro docs",
    "context7",
    "deepwiki",
    "exa",
    "filesystem",
    "github",
    "memory",
    "nixos",
    "playwright",
    "searxng",
    "sequential-thinking",
)
OTHER_SERVERS = ("t3-code", "t3-code-direct")


def correction_labels(message):
    # Limit the classification to the opening line. Long quoted logs and
    # injected instruction blocks elsewhere in the message do not contribute.
    first_line = message.strip().partition("\n")[0][:400]
    return [
        label
        for label, pattern in CORRECTIONS.items()
        if re.search(pattern, first_line, re.IGNORECASE)
    ]


def mcp_bucket(tool):
    if not isinstance(tool, str):
        return "missing_tool_name"
    lowered = tool.lower()
    for server in (*OPENCODE_SERVERS, *OTHER_SERVERS):
        name = server.lower()
        if lowered.startswith((f"mcp__{name}__", f"{name}.")):
            return server
    if lowered.startswith("mcp__"):
        return "other_explicit_mcp"
    return "unattributed"


EVENTS = """
    SELECT
        i.thread_id, i.type, i.status,
        t.default_provider = 'opencode',
        CASE i.type
            WHEN 'user_message' THEN json_extract(i.payload_json, '$.text')
            WHEN 'dynamic_tool' THEN json_extract(i.payload_json, '$.toolName')
        END,
        CASE WHEN i.type = 'user_message' THEN EXISTS (
            SELECT 1 FROM orchestration_v2_projection_turn_items earlier
            WHERE earlier.thread_id = i.thread_id AND earlier.ordinal < i.ordinal
            AND earlier.type = 'assistant_message' AND earlier.status = 'completed'
        ) ELSE 0 END
    FROM orchestration_v2_projection_turn_items i
    JOIN orchestration_v2_projection_threads t ON t.thread_id = i.thread_id
    WHERE t.deleted_at IS NULL
      AND i.updated_at >= ? AND i.updated_at < ?
      AND i.type IN ('user_message', 'dynamic_tool', 'command_execution')
      AND i.status IN ('completed', 'failed')
      AND CASE
        WHEN i.type != 'user_message' THEN 1
        WHEN i.status = 'completed' AND json_valid(i.payload_json)
        THEN json_extract(i.payload_json, '$.createdBy') = 'user'
        ELSE 0
      END
"""


def aggregate(db, since, until):
    coverage = Counter(
        human_messages=0,
        human_followups=0,
        correction_candidate_messages=0,
        terminal_commands=0,
        failed_commands=0,
        terminal_dynamic_tools=0,
        opencode_default_terminal_dynamic_tools=0,
    )
    threads = set()
    human_threads = set()
    candidate_threads = set()
    corrections = Counter(dict.fromkeys(CORRECTIONS, 0))
    mcp = Counter(dict.fromkeys((*OPENCODE_SERVERS, *OTHER_SERVERS), 0))
    opencode_mcp = mcp.copy()
    for thread, kind, status, opencode_default, value, followup in db.execute(
        EVENTS, (since, until)
    ):
        threads.add(thread)
        if kind == "user_message":
            human_threads.add(thread)
            coverage["human_messages"] += 1
            if followup and isinstance(value, str):
                coverage["human_followups"] += 1
                labels = correction_labels(value)
                if labels:
                    candidate_threads.add(thread)
                    coverage["correction_candidate_messages"] += 1
                    corrections.update(labels)
        elif kind == "command_execution":
            coverage["terminal_commands"] += 1
            coverage["failed_commands"] += status == "failed"
        else:
            coverage["terminal_dynamic_tools"] += 1
            bucket = mcp_bucket(value)
            mcp[bucket] += 1
            if opencode_default:
                coverage["opencode_default_terminal_dynamic_tools"] += 1
                opencode_mcp[bucket] += 1
    coverage["threads_with_counted_events"] = len(threads)
    coverage["threads_with_human_messages"] = len(human_threads)
    coverage["threads_with_correction_candidates"] = len(candidate_threads)
    return {
        "window": {"from_inclusive_utc": since, "to_exclusive_utc": until},
        "coverage": dict(coverage),
        "correction_candidates": dict(corrections),
        "dynamic_tools_by_namespace": dict(mcp),
        "opencode_default_dynamic_tools_by_namespace": dict(opencode_mcp),
        "limits": [
            "Counts cover terminal items in the local T3 v2 projection by updated time.",
            "Human follow-ups require a prior completed assistant message in the same thread.",
            "Correction candidates are opening-line correlations. Labels can overlap.",
            "Failed commands reflect recorded status and include deliberate probes.",
            "MCP counts cover explicit namespace evidence in recorded dynamic tools.",
            "OpenCode attribution uses thread defaults. Model switches and direct CLI calls can escape this view.",
            "Zero observed calls cannot establish that a server is unused.",
        ],
    }


def audit(database, since, until):
    uri = database.expanduser().resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        return aggregate(db, since, until)


def native_opencode_usage(database, since, until):
    by_server = Counter(dict.fromkeys(OPENCODE_SERVERS, 0))
    uri = database.expanduser().resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        # OpenCode 1 stored tool metadata in part.data under the tool key.
        rows = db.execute(
            """
            SELECT json_extract(data, '$.tool'), count(*) FROM part
            WHERE time_updated >= ? AND time_updated < ?
            AND json_extract(data, '$.type') = 'tool'
            GROUP BY 1
            """,
            (since, until),
        )
        for name, count in rows:
            bucket = "unattributed"
            if isinstance(name, str):
                for server in OPENCODE_SERVERS:
                    prefix = server.lower().replace(" ", "_") + "_"
                    if name.lower().startswith(prefix):
                        bucket = server
                        break
            by_server[bucket] += count
        last_update = db.execute("SELECT max(time_updated) FROM part").fetchone()[0]
        v2_items = (
            db.execute(
                "SELECT count(*) FROM session_part WHERE time_updated >= ? AND time_updated < ?",
                (since, until),
            ).fetchone()[0]
            if db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'session_part'"
            ).fetchone()
            else None
        )
    return {
        "legacy_tool_parts_in_window": sum(by_server.values()),
        "latest_retained_legacy_part_utc": (
            utc_timestamp(datetime.fromtimestamp(last_update / 1000, tz=timezone.utc))
            if last_update is not None
            else None
        ),
        "v2_parts_in_window_unclassified": v2_items,
        **by_server,
    }


def utc_timestamp(value):
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument(
        "--database", type=Path, default=Path.home() / ".t3/userdata/statev2.sqlite"
    )
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    parser.add_argument(
        "--opencode-database", type=Path, default=data_home / "opencode/opencode.db"
    )
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args()
    if not 1 <= args.days <= 3650:
        parser.error("--days must be between 1 and 3650")
    until = datetime.now(timezone.utc)
    try:
        report = audit(
            args.database,
            utc_timestamp(until - timedelta(days=args.days)),
            utc_timestamp(until),
        )
    except sqlite3.Error:
        parser.exit(
            1, "Could not read the T3 v2 projection. Check --database and its schema.\n"
        )
    try:
        legacy_usage = native_opencode_usage(
            args.opencode_database,
            int((until - timedelta(days=args.days)).timestamp() * 1000),
            int(until.timestamp() * 1000),
        )
    except sqlite3.Error:
        report["limits"].append(
            "Native OpenCode database or its legacy part table is unavailable."
        )
    else:
        report["native_opencode_legacy_tool_parts_by_namespace"] = legacy_usage
        report["limits"].append(
            "Native OpenCode counts use legacy tool parts and known name prefixes. "
            "V2 parts are counted for coverage only."
        )
    if args.as_json:
        print(json.dumps(report, indent=2))
    else:
        for section, values in report.items():
            print(section.replace("_", " ").capitalize())
            if section == "limits":
                for value in values:
                    print(f"  {value}")
            else:
                for key, value in values.items():
                    print(f"  {key.replace('_', ' ')}  {value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
