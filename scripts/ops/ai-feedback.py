"""Summarize correction and workflow signals from the local T3 projection."""

import argparse
import hashlib
import importlib.util
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

MAX_TOOL_CALLS_PER_PERIOD = 20_000
MAX_CANDIDATES_PER_PERIOD = 500
MAX_CONTEXT_ITEMS = 12
MAX_REQUESTS = 5_000
REPEAT_WINDOW = timedelta(minutes=30)

AUDIT_PATH = Path(__file__).with_name("ai-audit.py")
AUDIT_SPEC = importlib.util.spec_from_file_location("ai_audit", AUDIT_PATH)
AI_AUDIT = importlib.util.module_from_spec(AUDIT_SPEC)
AUDIT_SPEC.loader.exec_module(AI_AUDIT)

CATEGORIES = {
    "project knowledge": "Review project-specific facts and target selection.",
    "regression test": "Add or strengthen a regression test for the observed failure.",
    "verification/workflow": "Review the verification or handoff workflow.",
    "memory review": "Review whether the relevant saved memory is accurate and current.",
}

TOOL_EVENTS = "('dynamic_tool', 'command_execution')"
PROJECTION = "orchestration_v2_projection_"
RUN_STATUSES = ("completed", "failed", "cancelled", "interrupted")
ERROR_CLASSES = (
    "provider_error",
    "transport_error",
    "usage_limit",
    "validation_error",
)
CONTINUATION_LABELS = {"continue_work", "resume_after_interruption"}
PUBLIC_MODEL = re.compile(
    r"(?:auto|github-copilot/auto|(?:gpt-|claude-|gemini-|foundry/|opencode/|llama-cpp/)"
    r"[a-z0-9][a-z0-9.-]{0,62})",
    re.IGNORECASE,
)


def timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def iso(value):
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def has_table(db, name):
    return (
        db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = ?", (name,)
        ).fetchone()
        is not None
    )


def index_window(db, start, end):
    """Copy the window's item metadata, no payloads, into a temporary table.

    The projection has no index on updated_at, so every query by time reads the
    whole table, gigabytes on a used installation. Scan it once per report and
    fetch payloads by rowid. The table keeps scan order, which bounds the LIMITs.
    """
    db.execute("DROP TABLE IF EXISTS temp.feedback_window")
    db.execute(
        f"""
        CREATE TEMP TABLE feedback_window AS
        SELECT i.rowid AS item, i.thread_id, i.ordinal, i.type, i.status, i.updated_at
        FROM {PROJECTION}turn_items i
        CROSS JOIN {PROJECTION}threads t ON t.thread_id = i.thread_id
        WHERE t.deleted_at IS NULL AND i.updated_at >= ? AND i.updated_at < ?
          AND i.type IN ('dynamic_tool', 'command_execution', 'approval_request', 'error')
        """,
        (start, end),
    )
    # Visit rows in report order without sorting their JSON payloads.
    db.execute(
        "CREATE INDEX temp.feedback_order ON feedback_window(thread_id, ordinal)"
    )


def period_failure_count(db, start, end):
    return db.execute(
        f"""
        SELECT count(*) FROM temp.feedback_window
        WHERE updated_at >= ? AND updated_at < ?
          AND type IN {TOOL_EVENTS} AND status = 'failed'
        """,
        (start, end),
    ).fetchone()[0]


def tool_calls(db, start, end):
    return db.execute(
        f"""
        SELECT i.thread_id, i.type, i.status, i.updated_at,
          CASE WHEN json_valid(i.payload_json) THEN
            substr(CASE WHEN i.type = 'dynamic_tool'
              THEN json_extract(i.payload_json, '$.toolName')
              ELSE 'command_execution' END, 1, 200)
          END,
          CASE WHEN json_valid(i.payload_json) THEN
            substr(json_extract(i.payload_json, '$.input'), 1, 1024)
          END
        FROM temp.feedback_window w
        CROSS JOIN orchestration_v2_projection_turn_items i ON i.rowid = w.item
        WHERE w.updated_at >= ? AND w.updated_at < ?
          AND w.type IN {TOOL_EVENTS} AND w.status IN ('completed', 'failed')
        ORDER BY w.thread_id, w.ordinal
        LIMIT ?
        """,
        (start, end, MAX_TOOL_CALLS_PER_PERIOD),
    )


def call_signature(kind, name, input_value):
    if not isinstance(name, str):
        return None
    if input_value is None:
        normalized_input = ""
    else:
        try:
            normalized_input = json.dumps(
                json.loads(input_value), sort_keys=True, separators=(",", ":")
            )
        except (TypeError, ValueError):
            normalized_input = str(input_value)
    material = f"{kind}\0{name.lower()}\0{normalized_input}".encode()
    return hashlib.sha256(material).digest()


def looks_like_read(name):
    tokens = re.findall(r"[a-z0-9]+", name.lower())
    return any(
        token in {"read", "list", "search", "get", "fetch", "query", "inspect"}
        for token in tokens
    )


def repeated_call_counts(db, start, end):
    counts = Counter(retries=0)
    last_by_signature = {}
    repeated_read_signatures = set()
    for thread, kind, status, raw_time, name, input_value in tool_calls(db, start, end):
        current_time = timestamp(raw_time)
        signature = call_signature(kind, name, input_value)
        if current_time is None or signature is None:
            continue
        key = (thread, kind, signature)
        previous = last_by_signature.get(key)
        if (
            previous is not None
            and timedelta(0) <= current_time - previous[0] <= REPEAT_WINDOW
        ):
            if previous[1] == "failed":
                counts["retries"] += 1
            if kind == "dynamic_tool" and looks_like_read(name):
                repeated_read_signatures.add(key)
        last_by_signature[key] = (current_time, status)
    counts["repeated_reads"] = len(repeated_read_signatures)
    return counts


def delegated_worker_metrics(db, start, end):
    rows = db.execute(
        """
        SELECT i.thread_id, i.payload_json
        FROM temp.feedback_window w
        CROSS JOIN orchestration_v2_projection_turn_items i ON i.rowid = w.item
        WHERE w.updated_at >= ? AND w.updated_at < ?
          AND w.type = 'dynamic_tool' AND w.status = 'completed'
        ORDER BY w.thread_id, w.ordinal
        LIMIT ?
        """,
        (start, end, MAX_TOOL_CALLS_PER_PERIOD + 1),
    )

    signatures = Counter()
    review_dispatches = Counter()
    for position, (thread_id, payload_json) in enumerate(rows):
        if position >= MAX_TOOL_CALLS_PER_PERIOD:
            return None, None
        try:
            payload = json.loads(payload_json)
        except (TypeError, ValueError):
            return None, None
        tool_name = payload.get("toolName")
        if (
            not isinstance(tool_name, str)
            or tool_name.rsplit("__", 1)[-1] != "delegate_task"
        ):
            continue
        tool_input = payload.get("input")
        if isinstance(tool_input, str):
            try:
                tool_input = json.loads(tool_input)
            except (TypeError, ValueError):
                return None, None
        if not isinstance(tool_input, dict):
            return None, None
        brief = tool_input.get("task")
        if not isinstance(brief, str) or not brief.strip():
            return None, None

        signature = hashlib.sha256(brief.encode()).digest()
        signatures[(thread_id, signature)] += 1
        if re.search(r"\breview\b", brief, re.IGNORECASE):
            review_dispatches[thread_id] += 1

    repeated_brief_groups = sum(count > 1 for count in signatures.values())
    review_rounds_beyond_two = sum(
        max(count - 2, 0) for count in review_dispatches.values()
    )
    return repeated_brief_groups, review_rounds_beyond_two


def approval_durations(db, start, end):
    rows = db.execute(
        """
        SELECT CASE WHEN json_valid(i.payload_json)
          THEN json_extract(i.payload_json, '$.startedAt') END,
          CASE WHEN json_valid(i.payload_json)
          THEN json_extract(i.payload_json, '$.completedAt') END
        FROM temp.feedback_window w
        CROSS JOIN orchestration_v2_projection_turn_items i ON i.rowid = w.item
        WHERE w.updated_at >= ? AND w.updated_at < ?
          AND w.type = 'approval_request' AND w.status = 'completed'
        LIMIT 20_000
        """,
        (start, end),
    )
    durations = []
    for started, completed in rows:
        start_time = timestamp(started)
        end_time = timestamp(completed)
        if start_time is None or end_time is None:
            continue
        seconds = (end_time - start_time).total_seconds()
        if 0 <= seconds <= 7 * 24 * 60 * 60:
            durations.append(seconds)
    return durations


def intervention_free_proxy(db, start, end):
    if not has_table(db, "orchestration_v2_projection_provider_turns"):
        return None, None
    if not has_table(db, "orchestration_v2_projection_runtime_requests"):
        return None, None
    if not has_table(db, "orchestration_v2_projection_turn_items"):
        return None, None
    rows = db.execute(
        """
        SELECT count(*), sum(CASE WHEN
          NOT EXISTS (
            SELECT 1 FROM orchestration_v2_projection_runtime_requests r
            WHERE r.provider_turn_id = p.provider_turn_id AND r.kind = 'user_input'
          ) AND NOT EXISTS (
            SELECT 1 FROM orchestration_v2_projection_turn_items i
            WHERE i.thread_id = p.thread_id AND i.type = 'approval_request'
              AND i.provider_turn_id = p.provider_turn_id
          ) THEN 1 ELSE 0 END)
        FROM orchestration_v2_projection_provider_turns p
        JOIN orchestration_v2_projection_threads t ON t.thread_id = p.thread_id
        WHERE t.deleted_at IS NULL AND p.status = 'completed'
          AND p.completed_at >= ? AND p.completed_at < ?
        """,
        (start, end),
    ).fetchone()
    total, uninterrupted = rows
    return total, uninterrupted or 0


def candidate_rows(db, start, end):
    return db.execute(
        """
        SELECT i.thread_id, i.ordinal,
          CASE WHEN json_valid(i.payload_json)
          THEN substr(json_extract(i.payload_json, '$.text'), 1, 400) END
        FROM orchestration_v2_projection_turn_items i
        JOIN orchestration_v2_projection_threads t ON t.thread_id = i.thread_id
        WHERE t.deleted_at IS NULL AND i.updated_at >= ? AND i.updated_at < ?
          AND i.type = 'user_message' AND i.status = 'completed'
          AND json_valid(i.payload_json)
          AND json_extract(i.payload_json, '$.createdBy') = 'user'
          AND EXISTS (
            SELECT 1 FROM orchestration_v2_projection_turn_items earlier
            WHERE earlier.thread_id = i.thread_id AND earlier.ordinal < i.ordinal
              AND earlier.type = 'assistant_message' AND earlier.status = 'completed'
          )
        ORDER BY i.updated_at DESC, i.thread_id, i.ordinal DESC
        LIMIT ?
        """,
        (start, end, MAX_CANDIDATES_PER_PERIOD),
    ).fetchall()


def preceding_evidence(db, thread, ordinal):
    row = db.execute(
        """
        SELECT coalesce(max(ordinal), 0)
        FROM orchestration_v2_projection_turn_items
        WHERE thread_id = ? AND ordinal < ? AND type = 'user_message'
        """,
        (thread, ordinal),
    ).fetchone()
    previous_user_ordinal = row[0]
    return db.execute(
        """
        SELECT type, status,
          CASE WHEN type = 'assistant_message' AND json_valid(payload_json)
            THEN substr(json_extract(payload_json, '$.text'), 1, 400) END,
          CASE WHEN type = 'dynamic_tool' AND json_valid(payload_json)
            THEN substr(json_extract(payload_json, '$.toolName'), 1, 200) END
        FROM orchestration_v2_projection_turn_items
        WHERE thread_id = ? AND ordinal > ? AND ordinal < ?
          AND type IN ('assistant_message', 'dynamic_tool', 'command_execution')
          AND status IN ('completed', 'failed')
        ORDER BY ordinal DESC LIMIT ?
        """,
        (thread, previous_user_ordinal, ordinal, MAX_CONTEXT_ITEMS),
    ).fetchall()


def category_for(labels, evidence):
    if not evidence:
        return "verification/workflow"
    tool_evidence = any(
        kind in {"dynamic_tool", "command_execution"}
        for kind, _status, _text, _tool_name in evidence
    )
    memory_evidence = any(
        (
            kind == "dynamic_tool"
            and isinstance(tool_name, str)
            and "memory" in tool_name.lower()
        )
        or (
            kind == "assistant_message"
            and isinstance(text, str)
            and re.search(r"\bmem(?:ory|ories)\b|gedächtnis", text, re.IGNORECASE)
        )
        for kind, _status, text, tool_name in evidence
    )
    if memory_evidence:
        return "memory review"
    if "wrong_target" in labels and tool_evidence:
        return "project knowledge"
    failed_tool_evidence = any(
        kind in {"dynamic_tool", "command_execution"} and status == "failed"
        for kind, status, _text, _tool_name in evidence
    )
    if failed_tool_evidence and (
        "reported_problem_persists" in labels or "requested_action_missed" in labels
    ):
        return "regression test"
    return "verification/workflow"


def corrections_for_period(db, start, end):
    counts = Counter(dict.fromkeys(CATEGORIES, 0))
    nudges = []
    for thread, ordinal, message in candidate_rows(db, start, end):
        if not isinstance(message, str):
            continue
        labels = AI_AUDIT.correction_labels(message)
        if CONTINUATION_LABELS.intersection(labels):
            nudges.append((thread, ordinal))
        if labels:
            counts[category_for(labels, preceding_evidence(db, thread, ordinal))] += 1
    return counts, nudges


def historical_outcomes(db, start, end, nudges):
    if not all(has_table(db, PROJECTION + name) for name in ("runs", "subagents")):
        return None

    runs = {}
    groups = defaultdict(Counter)
    modes = defaultdict(Counter)
    for run_id, raw_model, raw_status, mode, tool_failures in db.execute(
        f"""
        SELECT r.run_id,
          CASE WHEN json_valid(r.payload_json)
            THEN json_extract(r.payload_json, '$.modelSelection.model') END,
          r.status,
          CASE WHEN EXISTS (
            SELECT 1 FROM {PROJECTION}subagents s WHERE s.child_thread_id = r.thread_id
          ) THEN 'worker'
          WHEN EXISTS (
            SELECT 1 FROM {PROJECTION}subagents s
            WHERE s.thread_id = r.thread_id AND s.run_id = r.run_id
              AND s.started_at <= r.completed_at
          ) THEN 'swarm' ELSE 'solo' END,
          (
            SELECT count(*) FROM {PROJECTION}turn_items i
            WHERE i.thread_id = r.thread_id AND i.run_id = r.run_id
              AND i.type IN {TOOL_EVENTS} AND i.status = 'failed'
          )
        FROM {PROJECTION}runs r
        JOIN {PROJECTION}threads t ON t.thread_id = r.thread_id
        WHERE t.deleted_at IS NULL AND r.completed_at >= ? AND r.completed_at < ?
          AND r.status IN ('completed', 'failed', 'cancelled', 'interrupted')
        """,
        (start, end),
    ):
        model = (
            raw_model
            if isinstance(raw_model, str) and PUBLIC_MODEL.fullmatch(raw_model)
            else "unknown"
        )
        runs[run_id] = (model, mode)
        for aggregate in (groups[(model, mode)], modes[mode]):
            aggregate["runs"] += 1
            aggregate[raw_status] += 1
            aggregate["toolFailures"] += tool_failures

    attributed_nudges = 0
    for thread, ordinal in nudges:
        prior = db.execute(
            f"""
            SELECT run_id FROM {PROJECTION}turn_items
            WHERE thread_id = ? AND ordinal < ? AND type = 'assistant_message'
              AND status = 'completed'
            ORDER BY ordinal DESC LIMIT 1
            """,
            (thread, ordinal),
        ).fetchone()
        if prior and prior[0] in runs:
            attributed_nudges += 1
            model, mode = runs[prior[0]]
            groups[(model, mode)]["continuationNudges"] += 1
            modes[mode]["continuationNudges"] += 1

    errors = Counter()
    errors_by_run = Counter()
    for run_id, raw_class in db.execute(
        f"""
        SELECT i.run_id, CASE WHEN json_valid(i.payload_json)
          THEN json_extract(i.payload_json, '$.failure.class') END
        FROM temp.feedback_window w
        CROSS JOIN {PROJECTION}turn_items i ON i.rowid = w.item
        WHERE w.updated_at >= ? AND w.updated_at < ?
          AND w.type = 'error' AND w.status IN ('failed', 'interrupted')
        """,
        (start, end),
    ):
        category = raw_class if raw_class in ERROR_CLASSES else "unknown"
        errors[category] += 1
        if run_id in runs:
            errors_by_run[(run_id, category)] += 1
            model, mode = runs[run_id]
            groups[(model, mode)]["errorEvents"] += 1
            modes[mode]["errorEvents"] += 1

    distinct_runs = Counter(category for _, category in errors_by_run)
    fields = (
        *RUN_STATUSES,
        "runs",
        "toolFailures",
        "continuationNudges",
        "errorEvents",
    )
    return {
        "byModel": [
            {"model": model, "mode": mode, **{key: counts[key] for key in fields}}
            for (model, mode), counts in sorted(groups.items())
        ],
        "byMode": {
            mode: {key: counts[key] for key in fields}
            for mode, counts in sorted(modes.items())
        },
        "continuationNudges": len(nudges),
        "attributedNudges": attributed_nudges,
        "errors": {
            category: {"events": count, "runs": distinct_runs[category]}
            for category, count in sorted(errors.items())
        },
    }


OUTCOMES = ("accepted", "corrected", "nudged", "reopened", "failed", "unknown")
# Session controls and answers to the agent's own questions judge nothing.
CONTROL = re.compile(r"^/(?:compact|clear|model|goal (?:clear|resume|pause))\b")
PERSISTS = re.compile(
    r"^still[?.! ]*$|\bstill (?:not|no\b|broken|wrong|fail\w*|doesn|does not|can['’]?t|cannot|"
    r"the same|happen\w*|see\w*|show\w*|get\w*)|immer noch|\bschon wieder\b|"
    r"\bbroken again\b|\bsame (?:error|problem|issue)\b|"
    r"(?:geht|funktioniert|klappt|läuft|lädt)\w* (?:\w+ ){0,2}(?:nicht|ned|nich)\b|"
    r"\b(?:does(?:n['’]?t| not)|not) (?:work|load)",
    re.IGNORECASE,
)
CLAIMED = re.compile(
    r"\b(?:done|fixed|finished|complete[d]?|deployed|merged|committed|pushed|works now|"
    r"fertig|erledigt|behoben|gefixt|umgesetzt|funktioniert|committet|gepusht|gemergt)\b",
    re.IGNORECASE,
)
SIGNALS = (
    (
        "nudged",
        "nudge",
        r"^(?:please )?(?:continue|keep going|go on|proceed)\b|"
        r"^(?:mach(?:e)? )?weiter(?:machen)?\b|^[?.! ]*\?[?.! ]*$|^\.+$|"
        r"\bmach (?:\w+ ){0,2}weiter\b|\bhör(?:st|e)? (?:\w+ ){0,3}auf\b|"
        r"\bnicht aufhören\b|\bdon['’]?t stop\b|\bwhy (?:did|do) you (?:keep )?stop|"
        r"\bare you (?:done|finished)\b|\bbist du (?:schon )?fertig\b|"
        r"\bist (?:\w+ ){0,3}(?:schon )?fertig\?|\bany (?:progress|update)\b|"
        r"\bwie (?:läuft|weit)",
    ),
    (
        "corrected",
        "rejected",
        r"^(?:no+|nope|nah|nein|ne|nono)\b(?! (?:problem|worries|rush))|"
        r"\b(?:falsch|wrong)\b|\bnot what i\b|\bi meant\b|\bich meinte\b|"
        r"\bmeinte ich\b|\binstead\b|\bstattdessen\b|\bwtf\b|\bcooked\b|"
        r"\bi (?:don['’]?t|do not) like\b|\bkein fan\b|\bgefällt mir nicht\b|"
        r"\bwhy (?:did|does) (?:you|it)\b|\b(?:warum|wieso) (?:hast|steht|ist|zeigt)\b|"
        r"\bich hab(?:e)? (?:doch )?gesagt\b|\byou should(?:n['’]?t| not)\b|"
        r"\bdu (?:sollst|solltest|hast (?:doch|immer))\b|\brevert\b|\bundo\b|"
        r"\brückgängig\b|\b(?:entfern\w*|nimm) (?:\S+ ){0,3}wieder\b",
    ),
    (
        "accepted",
        "acknowledged",
        r"^(?:thanks|thank you|thx|danke|perfe[ck]t|great|super|nice|awesome|geil|top|"
        r"passt|sieht gut aus|looks good|lgtm|ok(?:ay)?|yes|yep|yeah|ja|jo|jup|sure|"
        r"go|do (?:it|that|all)|mach das|gemacht|switched|geswitched|rebuil[dt]ed|"
        r"merge|ship it|läuft|works)\b",
    ),
    (
        "accepted",
        "new_topic",
        r"^also (?:set ?up|add|make|create|check|fix|please)\b|"
        r"^(?:next|another|one more|btw|außerdem|als nächstes|noch (?:was|etwas))\b|"
        r"^(?:can|could) you also\b|^kannst du (?:auch|noch)\b|^new task\b",
    ),
)


def opening(message):
    """The first words the user wrote, without leading attachments and quotes."""
    text = re.sub(r"^(?:\s|!?\[[^\]]*\]\([^)]*\))+", "", message)
    return text.partition("\n")[0][:300].strip()


def judge(message, claimed):
    """Return (outcome, signal) for the message that followed a request."""
    text = opening(message)
    labels = AI_AUDIT.correction_labels(text)
    if PERSISTS.search(text):
        return ("reopened" if claimed else "corrected"), "problem_persists"
    for label in ("wrong_target", "requested_action_missed"):
        if label in labels:
            return "corrected", label
    for outcome, signal, pattern in SIGNALS:
        # "Läuft alles?" asks; it does not acknowledge.
        if signal == "acknowledged" and text.endswith("?"):
            continue
        if re.search(pattern, text, re.IGNORECASE):
            return outcome, signal
    return "unknown", "unclear_follow_up"


def request_rows(db, start, end):
    return db.execute(
        f"""
        SELECT i.thread_id, i.ordinal, i.run_id,
          coalesce(json_extract(i.payload_json, '$.startedAt'), i.updated_at),
          substr(json_extract(i.payload_json, '$.text'), 1, 2000),
          json_extract(i.payload_json, '$.messageId'),
          CASE WHEN json_valid(t.payload_json) THEN
            json_extract(t.payload_json, '$.lineage.rootThreadId') END
        FROM {PROJECTION}turn_items i
        JOIN {PROJECTION}threads t ON t.thread_id = i.thread_id
        WHERE t.deleted_at IS NULL AND i.updated_at >= ? AND i.updated_at < ?
          AND i.type = 'user_message' AND i.status = 'completed'
          AND CASE WHEN json_valid(i.payload_json)
            THEN json_extract(i.payload_json, '$.createdBy') = 'user' ELSE 0 END
        ORDER BY i.updated_at DESC, i.ordinal DESC
        LIMIT ?
        """,
        (start, end, MAX_REQUESTS),
    ).fetchall()


def request_outcomes(db, start, end):
    """Judge each request by what the user did next in the same root thread.

    Returns the aggregate and the private (signal, thread, run ordinal) of every
    correction, or (None, []) without the run tables.
    """
    if not all(has_table(db, PROJECTION + name) for name in ("runs", "subagents")):
        return None, []
    roots = defaultdict(list)
    for thread, ordinal, run_id, sent, text, message_id, root in request_rows(
        db, start, end
    ):
        if not isinstance(text, str) or CONTROL.match(text.strip()):
            continue
        if str(message_id).startswith("async-answer"):
            continue
        roots[root or thread].append((sent, ordinal, thread, run_id, text))

    totals = Counter()
    groups = defaultdict(Counter)
    modes = defaultdict(Counter)
    corrections = []
    no_follow_up = 0
    for messages in roots.values():
        messages.sort(key=lambda item: (item[0], item[1]))
        for index, (_, _, thread, run_id, _) in enumerate(messages):
            run = db.execute(
                f"""
                SELECT thread_id, ordinal, status, CASE WHEN json_valid(payload_json)
                  THEN json_extract(payload_json, '$.modelSelection.model') END
                FROM {PROJECTION}runs WHERE run_id = ?
                """,
                (run_id,),
            ).fetchone()
            if run is None:
                continue
            run_thread, run_ordinal, status, model = run
            if not (isinstance(model, str) and PUBLIC_MODEL.fullmatch(model)):
                model = "unknown"
            mode = (
                "swarm"
                if db.execute(
                    f"""SELECT 1 FROM {PROJECTION}subagents
                    WHERE thread_id = ? AND run_id = ? LIMIT 1""",
                    (run_thread, run_id),
                ).fetchone()
                else "solo"
            )
            following = messages[index + 1] if index + 1 < len(messages) else None
            resumed = (
                status != "failed"
                or db.execute(
                    f"""SELECT 1 FROM {PROJECTION}runs
                    WHERE thread_id = ? AND ordinal > ? AND status = 'completed'
                    LIMIT 1""",
                    (run_thread, run_ordinal),
                ).fetchone()
            )
            signal = None
            if not resumed:
                outcome = "failed"
            elif following is None:
                outcome = "unknown"
                no_follow_up += 1
            else:
                claimed = False
                if PERSISTS.search(opening(following[4])):
                    reply = db.execute(
                        f"""
                        SELECT CASE WHEN json_valid(payload_json)
                          THEN json_extract(payload_json, '$.text') END
                        FROM {PROJECTION}turn_items
                        WHERE run_id = ? AND type = 'assistant_message'
                          AND status = 'completed' AND (thread_id != ? OR ordinal < ?)
                        ORDER BY ordinal DESC LIMIT 1
                        """,
                        (run_id, following[2], following[1]),
                    ).fetchone()
                    claimed = bool(
                        reply and isinstance(reply[0], str) and CLAIMED.search(reply[0])
                    )
                outcome, signal = judge(following[4], claimed)
            if outcome in ("corrected", "reopened"):
                corrections.append((signal, thread, run_ordinal))
            for counts in (totals, groups[(model, mode)], modes[mode]):
                counts["requests"] += 1
                counts[outcome] += 1

    def row(counts):
        return {key: counts[key] for key in ("requests", *OUTCOMES)}

    return {
        **row(totals),
        "unknownWithoutFollowUp": no_follow_up,
        "byMode": {mode: row(counts) for mode, counts in sorted(modes.items())},
        "byModel": [
            {"model": model, "mode": mode, **row(counts)}
            for (model, mode), counts in sorted(groups.items())
        ],
    }, corrections


def recurring_corrections(corrections):
    """Private pointers for writing regression cases. No message text."""
    grouped = defaultdict(list)
    for signal, thread, run_ordinal in corrections:
        grouped[signal].append({"threadId": thread, "runOrdinal": run_ordinal})
    return [
        {"category": signal, "count": len(found), "occurrences": found}
        for signal, found in sorted(grouped.items(), key=lambda item: -len(item[1]))
        if len(found) > 1
    ]


def average(values):
    return round(sum(values) / len(values), 3) if values else None


def metric(label, value, unit, note):
    return {"label": label, "value": value, "unit": unit, "note": note}


def build_report(db, days, until, candidates=False):
    current_start = until - timedelta(days=days)
    previous_start = current_start - timedelta(days=days)
    previous_from, current_from, to = map(iso, (previous_start, current_start, until))

    index_window(db, previous_from, to)
    current_failures = period_failure_count(db, current_from, to)
    previous_failures = period_failure_count(db, previous_from, current_from)
    current_calls = repeated_call_counts(db, current_from, to)
    previous_calls = repeated_call_counts(db, previous_from, current_from)
    current_approvals = approval_durations(db, current_from, to)
    previous_approvals = approval_durations(db, previous_from, current_from)
    current_total, current_free = intervention_free_proxy(db, current_from, to)
    previous_total, previous_free = intervention_free_proxy(
        db, previous_from, current_from
    )
    current_corrections, current_nudges = corrections_for_period(db, current_from, to)
    previous_corrections, previous_nudges = corrections_for_period(
        db, previous_from, current_from
    )
    repeated_briefs, review_rounds_beyond_two = delegated_worker_metrics(
        db, current_from, to
    )

    metrics = [
        metric(
            "Tool failures",
            current_failures,
            "calls",
            "Failed dynamic tools and command executions in the window.",
        ),
        metric(
            "Tool failures vs prior period",
            current_failures - previous_failures,
            "calls",
            "Current window minus the immediately preceding window of equal length.",
        ),
        metric(
            "Tool retries",
            current_calls["retries"],
            "calls",
            "Exact same tool or command signature repeated within 30 minutes after a recorded failure; inputs are truncated to 1 KiB before hashing, proxy bounded to 20,000 calls per period.",
        ),
        metric(
            "Tool retries vs prior period",
            current_calls["retries"] - previous_calls["retries"],
            "calls",
            "Difference in the bounded signature-based retry proxy.",
        ),
        metric(
            "Repeated reads",
            current_calls["repeated_reads"],
            "signature groups",
            "Distinct identical dynamic-tool read signatures repeated within 30 minutes; inputs are truncated to 1 KiB before hashing, proxy bounded to 20,000 calls per period.",
        ),
        metric(
            "Repeated reads vs prior period",
            current_calls["repeated_reads"] - previous_calls["repeated_reads"],
            "signature groups",
            "Difference in the bounded repeated-read proxy.",
        ),
        metric(
            "Average approval duration",
            average(current_approvals),
            "seconds",
            "Mean completed approval_request duration from startedAt to completedAt; null when no valid durations exist.",
        ),
        metric(
            "Average approval duration vs prior period",
            (average(current_approvals) - average(previous_approvals))
            if current_approvals and previous_approvals
            else None,
            "seconds",
            "Difference between period means; null unless both periods contain valid approval durations.",
        ),
        metric(
            "Intervention-free completion proxy",
            current_free,
            "turns",
            "Completed provider turns with no linked user_input request or approval_request; proxy only, null if required tables are unavailable.",
        ),
        metric(
            "Intervention-free completion proxy vs prior period",
            (current_free - previous_free)
            if current_free is not None and previous_free is not None
            else None,
            "turns",
            "Difference in the completed-turn proxy; null if either period cannot be measured.",
        ),
        metric(
            "Intervention-free completion proxy rate",
            round(100 * current_free / current_total, 3) if current_total else None,
            "percent",
            "Proxy turns divided by completed provider turns; null when no completed turns are recorded.",
        ),
        metric(
            "Intervention-free completion proxy rate vs prior period",
            (
                round(100 * current_free / current_total, 3)
                - round(100 * previous_free / previous_total, 3)
            )
            if current_total
            and previous_total
            and current_free is not None
            and previous_free is not None
            else None,
            "percentage points",
            "Difference in proxy rates; null unless both periods have completed turns and required tables.",
        ),
        metric(
            "Unresolved checks",
            None,
            "checks",
            "Unavailable: command_execution completion records do not expose a structured check result, so a failed check cannot be distinguished from a later passing check without interpreting command output.",
        ),
        metric(
            "Repeated worker briefs",
            repeated_briefs,
            "brief groups",
            "Counts exact repeated delegate_task input.task strings within each thread; only hashes are retained in memory, no brief text is exported; null if delegation input is missing or the dynamic-tool query exceeds 20,000 rows.",
        ),
        metric(
            "Continuation nudges",
            len(current_nudges),
            "candidates",
            "Explicit continue/resume phrases after an assistant reply, from up to 500 recent user messages. Intent is unverified.",
        ),
        metric(
            "Continuation nudges vs prior period",
            len(current_nudges) - len(previous_nudges),
            "candidates",
            "Current window minus the immediately preceding window of equal length.",
        ),
        metric(
            "Review rounds beyond two",
            review_rounds_beyond_two,
            "dispatches",
            "Counts delegate_task calls whose task contains the word 'review' beyond the first two per thread; this is a text-keyword proxy for dispatched rounds, not evidence that a review completed; null if delegation input is missing or the dynamic-tool query exceeds 20,000 rows.",
        ),
        metric(
            "Premature completion candidates",
            None,
            "threads",
            "Unavailable: the projection fields used here do not expose structured unresolved-todo state or a worker-to-parent completion relationship, so premature completion cannot be established.",
        ),
    ]
    for category in CATEGORIES:
        metrics.append(
            metric(
                f"{category} corrections vs prior period",
                current_corrections[category] - previous_corrections[category],
                "candidates",
                "Difference in locally classified opening-line correction candidates; bounded to 500 recent user messages per period.",
            )
        )
    outcomes, corrected = request_outcomes(db, current_from, to)
    private = {"candidates": recurring_corrections(corrected)} if candidates else {}
    return {
        **private,
        "outcomes": outcomes,
        "metrics": metrics,
        "history": {
            "current": historical_outcomes(db, current_from, to, current_nudges),
            "prior": historical_outcomes(
                db, previous_from, current_from, previous_nudges
            ),
        },
        "corrections": [
            {
                "category": category,
                "count": current_corrections[category],
                "action": action,
            }
            for category, action in CATEGORIES.items()
        ],
    }


def audit(database, days, until=None, candidates=False):
    until = until or datetime.now(timezone.utc)
    uri = database.expanduser().resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db:
        db.execute("PRAGMA temp_store = MEMORY")
        # Row IDs must refer to the same snapshot throughout the report.
        db.execute("BEGIN")
        return build_report(db, days, until, candidates)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument(
        "--database", type=Path, default=Path.home() / ".t3/userdata/statev2.sqlite"
    )
    parser.add_argument(
        "--candidates",
        action="store_true",
        help="include private thread IDs of recurring corrections",
    )
    args = parser.parse_args()
    if not 1 <= args.days <= 3650:
        parser.error("--days must be between 1 and 3650")
    try:
        report = audit(args.database, args.days, candidates=args.candidates)
    except sqlite3.Error:
        parser.exit(
            1, "Could not read the T3 v2 projection. Check --database and its schema.\n"
        )
    json.dump(report, sys.stdout, ensure_ascii=False)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
