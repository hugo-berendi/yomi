"""Due and overdue Todoist tasks, for the morning report.

They go to the push only, never to the language model.
"""

import json
from datetime import datetime
from urllib.parse import urlencode
from urllib.request import Request, urlopen

URL = "https://api.todoist.com/api/v1/tasks/filter"
MAX_TASKS = 5


def tasks(token: str, now: datetime, timeout: float) -> list[str]:
    # "today" follows the time zone set in Todoist.
    query = urlencode({"query": "today | overdue", "lang": "en", "limit": 200})
    request = Request(f"{URL}?{query}", headers={"Authorization": f"Bearer {token}"})
    with urlopen(request, timeout=timeout) as response:
        return lines(json.load(response)["results"], now)


def lines(found: list[dict], now: datetime) -> list[str]:
    """One line per task: urgent ones first, then the longest overdue."""
    # Todoist counts the other way round: 4 is what the app calls p1.
    ordered = sorted(found, key=lambda task: (-task["priority"], task["due"]["date"]))
    shown = []
    for task in ordered[:MAX_TASKS]:
        late = task["due"]["date"][:10] < now.date().isoformat()
        name = " ".join(task["content"].split())[:60]
        shown.append(f"☐ {name}{' (überfällig)' if late else ''}")
    if len(ordered) > MAX_TASKS:
        shown.append(f"☐ und {len(ordered) - MAX_TASKS} weitere")
    return shown
