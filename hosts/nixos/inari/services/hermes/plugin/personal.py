"""Small, fixed API surface for Ciel's daily routines."""

import json
import re
import urllib.request
from datetime import date, timedelta
from urllib.parse import urlencode

from .planning import fits


def health(url):
    with urllib.request.urlopen(url, timeout=5) as response:
        endpoints = json.load(response)
    down, unknown = [], []
    for endpoint in endpoints:
        results = endpoint.get("results", [])[-3:]
        if len(results) < 3 or any(type(r.get("success")) is not bool for r in results):
            unknown.append(endpoint["name"])
        elif all(not r["success"] for r in results):
            down.append(endpoint["name"])
    return {"checked": len(endpoints), "three_failures": down, "unknown": unknown}


def todoist(token, path, body=None):
    request = urllib.request.Request(
        "https://api.todoist.com/api/v1/" + path,
        headers={"Content-Type": "application/json"},
        data=json.dumps(body).encode() if body is not None else None,
    )
    request.add_unredirected_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=12) as response:
        return json.load(response)


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", value):
        raise ValueError("Invalid Todoist id")
    return value


def is_private(project):
    # Todoist also issues public_key on restricted projects with public access off.
    return (
        project.get("is_shared") is False
        and "workspace_id" not in project
        and "inbox_project" in project
        and project.get("public_access") is False
        and (project.get("access") or {}).get("visibility") == "restricted"
    )


def undo(edit_id, api, store):
    rows = store.rows(
        "SELECT * FROM task_edits WHERE id=? AND undone_at IS NULL", edit_id
    )
    if not rows:
        return "Keine offene Änderung mit dieser Nummer."
    edit = rows[0]
    path = "tasks/" + identifier(edit["task_id"])
    task = api(path)
    if (
        task["id"] != edit["task_id"]
        or task["project_id"] != edit["project_id"]
        or task.get("updated_at") != edit["version"]
        or task.get("checked")
        or task.get("is_deleted")
    ):
        return "Aufgabe inzwischen geändert. Ich lasse sie wie sie ist."
    project = api("projects/" + identifier(edit["project_id"]))
    if project["id"] != edit["project_id"] or not is_private(project):
        return "Projekt nicht mehr eindeutig privat. Ich ändere nichts."
    restore = json.loads(edit["restore"])
    if not restore or set(restore) - {"priority", "due_date", "due_string", "due_lang"}:
        raise ValueError("Invalid undo fields")
    if "due_string" in restore and restore["due_string"] != "no date":
        raise ValueError("Invalid undo date")
    updated = api(path, restore)
    if updated["id"] != task["id"] or not matches(updated, restore):
        return "Rücknahme in Todoist nicht bestätigt. Bitte prüfen."
    store.mark_undone(edit_id)
    return f"Todoist-Änderung {edit_id} rückgängig gemacht."


def matches(task, body):
    if "priority" in body and task.get("priority") != body["priority"]:
        return False
    if "due_date" in body:
        return (task.get("due") or {}).get("date") == body["due_date"]
    return "due_string" not in body or "due" in task and task["due"] is None


def next_day(task, api, call_mcp, now):
    due = task.get("due") or {}
    if (
        task.get("checked")
        or task.get("is_deleted")
        or task.get("deadline")
        or not task.get("updated_at")
        or due.get("is_recurring") is not False
        or due.get("datetime")
        or date.fromisoformat(due["date"]) > now.date()
    ):
        raise ValueError(
            "Only unfinished flexible tasks due today or earlier without a deadline"
        )
    duration = task.get("duration") or {"amount": 30, "unit": "minute"}
    if duration["unit"] != "minute":
        raise ValueError("Cannot fit a multi-day task")
    minutes = duration["amount"]
    page = api("tasks/filter?" + urlencode({"query": "8 days", "limit": 100}))
    if page.get("next_cursor"):
        raise ValueError("Incomplete task list")
    for offset in range(1, 8):
        day = (now.date() + timedelta(days=offset)).isoformat()
        planned = [
            t
            for t in page["results"]
            if (t.get("due") or {}).get("date", "")[:10] == day
        ]
        if fits(call_mcp, now, offset, minutes, planned):
            return day
    raise ValueError("No verified opening in the next seven days")


def edit_summary(task, restore):
    title = " ".join((task.get("content") or task["id"]).split())[:100]
    changes = []
    if "due_date" in restore or "due_string" in restore:
        old = restore.get("due_date", "ohne Datum")
        changes.append(f"{old} → {task['due']['date']}")
    if "priority" in restore:
        changes.append(f"P{5 - restore['priority']} → P{5 - task['priority']}")
    return f"„{title}“ · {', '.join(changes)}"


def tasks(params, api, approvals, session, call_mcp, now, *, scheduled=False):
    action = params.get("action", "list")
    if action == "list":
        query = {"query": params.get("filter") or "today | overdue", "limit": 50}
        if params.get("cursor"):
            query["cursor"] = params["cursor"]
        page = api("tasks/filter?" + urlencode(query))
        return {
            "tasks": [
                {
                    k: t.get(k)
                    for k in (
                        "id",
                        "project_id",
                        "content",
                        "due",
                        "deadline",
                        "duration",
                        "labels",
                        "priority",
                    )
                }
                for t in page["results"]
            ],
            "next_cursor": page.get("next_cursor"),
        }
    if action not in ("capture", "organize", "reschedule"):
        raise ValueError("Unknown Todoist action")
    body = {}
    if "priority" in params:
        priority = params["priority"]
        if type(priority) is not int or priority not in range(1, 5):
            raise ValueError("Priority must be 1 through 4")
        body["priority"] = priority
    if "due_date" in params:
        body["due_date"] = date.fromisoformat(params["due_date"]).isoformat()
    if action == "capture":
        title = params["title"].strip()
        if not title:
            raise ValueError("Missing task title")
        # No project, parent, section or assignee: Todoist defaults to the Inbox.
        return api("tasks", {"content": title, **body})
    if not body and action != "reschedule":
        raise ValueError("Supply priority or due_date")
    path = "tasks/" + identifier(params["task_id"])
    task = api(path)
    project_id = identifier(task["project_id"])
    project = api("projects/" + project_id)
    if task["id"] != params["task_id"] or project["id"] != project_id:
        raise ValueError("Todoist returned a different task or project")
    if (
        action == "reschedule" or ("due_date" in body and task.get("due"))
    ) and params.get("flexibility_basis") not in (
        "hugo_instruction",
        "clear_task_context",
    ):
        return {
            "error": "Unclear flexibility. Leave the date unchanged and ask Hugo before moving it."
        }
    if action == "reschedule":
        if body or not is_private(project):
            raise ValueError(
                "Reschedule only supports private tasks without other edits"
            )
        body["due_date"] = next_day(task, api, call_mcp, now)
        if api(path).get("updated_at") != task["updated_at"] or not is_private(
            api("projects/" + project_id)
        ):
            raise ValueError("Task or project changed during planning")
    if "due_date" in body and task.get("due"):
        due = task["due"]
        if (
            due.get("is_recurring") is not False
            or "T" in due["date"]
            or due.get("datetime")
        ):
            raise ValueError("Preserve recurring or timed due dates")
    private = is_private(project)
    if not private:
        request = {"project_id": project_id, "task_id": task["id"], "changes": body}
        blocked = approvals.check("todoist_shared_change", request, session)
        if blocked:
            return {"approval_required": blocked["message"]}
    before = {k: task.get(k) for k in ("priority", "due")}
    updated = api(path, body)
    if (
        updated.get("id") != task["id"]
        or updated.get("project_id") != project_id
        or not matches(updated, body)
    ):
        return {
            "error": "Todoist did not confirm the requested values. Check before retrying."
        }
    result = {"previous": before, "task": updated}
    if private and updated.get("updated_at"):
        restore = {}
        if "priority" in body:
            restore["priority"] = task["priority"]
        if "due_date" in body:
            if task.get("due"):
                restore["due_date"] = task["due"]["date"]
            else:
                restore.update(due_string="no date", due_lang="en")
        report = edit_summary(updated, restore) if scheduled else None
        edit_id = approvals.store.record_edit(updated, restore, report)
        if report:
            result["report_queued"] = True
        result["undo"] = f"/task-undo {edit_id}"
    return result
