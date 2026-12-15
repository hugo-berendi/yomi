"""Find usable daytime gaps without reading calendar titles or changing events."""

import json
from datetime import datetime, timedelta


def instant(value, tz):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("Missing calendar offset")
    return parsed.astimezone(tz)


def openings(call_mcp, now, days_ahead, minutes, buffer, reserved=()):
    if any(type(n) is not int for n in (days_ahead, minutes, buffer)) or not (
        0 <= days_ahead <= 14 and 1 <= minutes <= 840 and 0 <= buffer <= 120
    ):
        raise ValueError("Invalid planning interval")
    day = now + timedelta(days=days_ahead)
    start = day.replace(hour=8, minute=0, second=0, microsecond=0)
    end = start.replace(hour=22)
    padding = timedelta(minutes=buffer)
    cursor = max(start, now)
    if cursor.second or cursor.microsecond:
        cursor = cursor.replace(second=0, microsecond=0) + timedelta(minutes=1)
    if cursor >= end:
        return []
    tz = now.tzinfo
    window = {"from": (cursor - padding).isoformat(), "to": (end + padding).isoformat()}
    reply = call_mcp("calendar", "get_free_busy", window)
    if not reply["ok"] or reply.get("truncated"):
        raise ValueError("Calendar unavailable")
    data = reply.get("structuredContent") or reply.get("result")
    if isinstance(data, str):
        data = json.loads(data)
    if (
        not isinstance(data, dict)
        or data.get("truncated")
        or data["count"] != len(data["busy"])
        or any(
            instant(data["window"][k], tz) != instant(v, tz) for k, v in window.items()
        )
        or any(
            not note.startswith("At least one calendar refused a free-busy query,")
            for note in data.get("notes", [])
        )
    ):
        raise ValueError("Calendar coverage incomplete")
    periods = list(reserved)
    for period in data["busy"]:
        if period.get("type") == "FREE":
            continue
        left, right = (instant(period[k], tz) for k in ("start", "end"))
        if right <= left:
            raise ValueError("Invalid busy period")
        periods.append((left - padding, right + padding))
    gaps = []
    for left, right in [*sorted(periods), (end, end)]:
        stop = min(left, end).replace(second=0, microsecond=0)
        if stop - cursor >= timedelta(minutes=minutes):
            gaps.append({"start": cursor.isoformat(), "end": stop.isoformat()})
        if right > cursor:
            cursor = right.replace(second=0, microsecond=0)
            if cursor < right:
                cursor += timedelta(minutes=1)
        if cursor >= end:
            break
    return gaps


def fits(call_mcp, now, offset, minutes, planned):
    """Treat timed tasks as busy and fit untimed work into the remaining gaps."""
    reserved, lengths = [], [minutes]
    for task in planned:
        duration = task.get("duration") or {"amount": 30, "unit": "minute"}
        if duration["unit"] != "minute" or duration["amount"] <= 0:
            return False
        due = task["due"]
        value = due.get("datetime") or due["date"]
        if "T" in value:
            start = datetime.fromisoformat(value)
            if start.tzinfo is None:
                if due.get("timezone") not in (None, str(now.tzinfo)):
                    return False
                start = start.replace(tzinfo=now.tzinfo)
            reserved.append((start, start + timedelta(minutes=duration["amount"])))
        else:
            lengths.append(duration["amount"])
    gaps = openings(call_mcp, now, offset, 1, 10, reserved)
    available = [
        (datetime.fromisoformat(g["end"]) - datetime.fromisoformat(g["start"]))
        // timedelta(minutes=1)
        for g in gaps
    ]
    for length in sorted(lengths, reverse=True):
        if not available or max(available) < length:
            return False
        available[available.index(max(available))] -= length
    return True
