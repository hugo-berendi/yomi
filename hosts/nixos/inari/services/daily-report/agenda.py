"""Today's events from Radicale, for the first line of the morning report.

They go to the push only, never to the language model.
"""

import base64
import re
import xml.etree.ElementTree as ET
from datetime import datetime, time, timedelta, timezone
from urllib.request import Request, urlopen

DAV = "{DAV:}"
CAL = "{urn:ietf:params:xml:ns:caldav}"
MAX_EVENTS = 8

# Radicale expands recurring events itself, so no recurrence rules here.
QUERY = """<C:calendar-query xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
<prop><C:calendar-data><C:expand start="{start}" end="{end}"/></C:calendar-data></prop>
<C:filter><C:comp-filter name="VCALENDAR"><C:comp-filter name="VEVENT">
<C:time-range start="{start}" end="{end}"/>
</C:comp-filter></C:comp-filter></C:filter></C:calendar-query>"""


def day_bounds(now: datetime) -> tuple[datetime, datetime]:
    """Local midnights; a day with a clock change is not 24 hours long."""
    start = datetime.combine(now.date(), time(), now.tzinfo)
    return start, datetime.combine(now.date() + timedelta(days=1), time(), now.tzinfo)


def parse_events(ics: str, now: datetime) -> list[tuple[str, str]]:
    """(time or "" for all day, title) of every event in one iCalendar text."""
    lines = re.sub(r"\r?\n[ \t]", "", ics).splitlines()
    events, event = [], None
    nested = 0
    for line in lines:
        name, _, value = line.partition(":")
        key = name.split(";")[0].upper()
        if line == "BEGIN:VEVENT":
            event, nested = {}, 0
        elif event is None:
            continue
        elif line == "END:VEVENT":
            if event.get("STATUS") != "CANCELLED" and "DTSTART" in event:
                events.append((clock(event["DTSTART"], now), title(event)))
            event = None
        elif key in ("BEGIN", "END"):
            nested += 1 if key == "BEGIN" else -1
        elif not nested:  # an alarm has a summary of its own
            event.setdefault(key, value)
    return events


def clock(start: str, now: datetime) -> str:
    if "T" not in start:
        return ""
    moment = datetime.strptime(start.rstrip("Z"), "%Y%m%dT%H%M%S")
    zone = timezone.utc if start.endswith("Z") else now.tzinfo
    local = moment.replace(tzinfo=zone).astimezone(now.tzinfo)
    # An event running since yesterday has no start to be on time for.
    return local.strftime("%H:%M") if local.date() == now.date() else ""


def title(event: dict) -> str:
    text = re.sub(r"\\[nN]", " ", event.get("SUMMARY", ""))
    return re.sub(r"\\(.)", r"\1", text).strip()[:60] or "ohne Titel"


def agenda(url: str, user: str, password: str, now: datetime, timeout: float) -> str:
    login = base64.b64encode(f"{user}:{password}".encode()).decode()

    def request(method: str, path: str, body: str) -> ET.Element:
        call = Request(
            url + path,
            data=body.encode(),
            method=method,
            headers={
                "Authorization": f"Basic {login}",
                "Content-Type": "application/xml",
                "Depth": "1",
            },
        )
        with urlopen(call, timeout=timeout) as response:
            return ET.fromstring(response.read())

    start, end = (
        moment.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        for moment in day_bounds(now)
    )
    home = request(
        "PROPFIND",
        f"/{user}/",
        '<propfind xmlns="DAV:"><prop><resourcetype/></prop></propfind>',
    )
    events = set()
    for collection in home.iter(f"{DAV}response"):
        if collection.find(f".//{CAL}calendar") is None:
            continue
        found = request(
            "REPORT",
            collection.findtext(f"{DAV}href"),
            QUERY.format(start=start, end=end),
        )
        for data in found.iter(f"{CAL}calendar-data"):
            events.update(parse_events(data.text or "", now))
    if not events:
        return "Heute: keine Termine"
    ordered = sorted(events)
    shown = [f"{at} {name}".strip() for at, name in ordered[:MAX_EVENTS]]
    if len(ordered) > MAX_EVENTS:
        shown.append(f"+{len(ordered) - MAX_EVENTS} weitere")
    return "Heute: " + " · ".join(shown)
