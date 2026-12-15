"""Small, fixed API surface for Ciel's daily routines."""

import json
import re
import urllib.request
from datetime import date
from urllib.parse import urlencode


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


def tasks(params, api, approvals, session):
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
                        "priority",
                    )
                }
                for t in page["results"]
            ],
            "next_cursor": page.get("next_cursor"),
        }
    if action not in ("capture", "organize"):
        raise ValueError("Expected list, capture or organize")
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
    if not body:
        raise ValueError("Supply priority or due_date")
    path = "tasks/" + identifier(params["task_id"])
    task = api(path)
    project_id = identifier(task["project_id"])
    project = api("projects/" + project_id)
    if task["id"] != params["task_id"] or project["id"] != project_id:
        raise ValueError("Todoist returned a different task or project")
    if "due_date" in body and task.get("due"):
        due = task["due"]
        if (
            due.get("is_recurring") is not False
            or "T" in due["date"]
            or due.get("datetime")
        ):
            raise ValueError("Preserve recurring or timed due dates")
    # Todoist also issues public_key on restricted projects with public access off.
    if not (
        project.get("is_shared") is False
        and "workspace_id" not in project
        and "inbox_project" in project
        and project.get("public_access") is False
        and (project.get("access") or {}).get("visibility") == "restricted"
    ):
        request = {"project_id": project_id, "task_id": task["id"], "changes": body}
        blocked = approvals.check("todoist_shared_change", request, session)
        if blocked:
            return {"approval_required": blocked["message"]}
    before = {k: task.get(k) for k in ("priority", "due")}
    return {"previous": before, "task": api(path, body)}
