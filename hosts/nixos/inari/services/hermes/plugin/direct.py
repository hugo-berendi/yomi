"""Gated calls Hugo asked for in so many words run; nothing else does.

Only when all of this is proven, never from what the model says:
- the running turn is the one Hermes started for a message Hugo sent in his
  DM and Hermes admitted (the turn's own MessageEvent, not internal, not
  steered by anyone else), within the window, and not cron, a delegated
  child or a fork;
- the operator configured a rule for the tool, and every argument is one the
  rule allows and can be read off Hugo's own text: the title and place
  appear in it as words, the date and time follow from it by the plain
  reading below, and the calendar is on the operator's list;
- the request has not used up its calls, and the same call is never
  exempted twice for one message.

Anything else (a word it cannot read, a field the rule does not allow, text
from mail or the web that Hugo did not type, a background turn) leaves the
call refused. Every call that runs this way is recorded in direct_calls.
"""

import datetime as dt
import re
import unicodedata
from zoneinfo import ZoneInfo

WEEKDAYS = {
    "montag": 0,
    "dienstag": 1,
    "mittwoch": 2,
    "donnerstag": 3,
    "freitag": 4,
    "samstag": 5,
    "sonntag": 6,
}
# "am Morgen", "heute Morgen" mean the morning, not tomorrow.
NOT_TOMORROW_AFTER = {"heute", "am", "jeden", "gestern", "diesen", "den", "morgen"}
# Words that shift or blur a clock time; with any of them, no time is read.
VAGUE_TIME = {
    "halb",
    "viertel",
    "dreiviertel",
    "früh",
    "vormittags",
    "mittags",
    "nachmittags",
    "abends",
    "nachts",
    "morgens",
    "gegen",
    "ungefähr",
    "circa",
    "ca",
}


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.findall(r"\w+", text))


def mentions(message: str, value) -> bool:
    """`value` occurs in `message` as whole words (case and punctuation aside)."""
    if not isinstance(value, str):
        return False
    words = normalize(value)
    return len(words) >= 2 and f" {words} " in f" {normalize(message)} "


def dates_in(message: str, today: dt.date) -> set[dt.date]:
    words = normalize(message).split()
    found = set()
    for i, word in enumerate(words):
        before = words[i - 1] if i else ""
        if word == "heute":
            found.add(today)
        elif word == "übermorgen":
            found.add(today + dt.timedelta(days=2))
        elif word == "morgen" and before not in NOT_TOMORROW_AFTER:
            found.add(today + dt.timedelta(days=1))
        elif word in WEEKDAYS:
            ahead = (WEEKDAYS[word] - today.weekday()) % 7
            found.add(today + dt.timedelta(days=ahead))
            if ahead == 0:
                found.add(today + dt.timedelta(days=7))
    for day, month, year in re.findall(
        r"(?<![\d.])(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})?(?![\d:])", message
    ):
        try:
            if year:
                found.add(
                    dt.date(
                        int(year) + (2000 if len(year) == 2 else 0),
                        int(month),
                        int(day),
                    )
                )
            else:
                date = dt.date(today.year, int(month), int(day))
                found.add(date if date >= today else date.replace(year=today.year + 1))
        except ValueError:
            continue
    for year, month, day in re.findall(
        r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)", message
    ):
        try:
            found.add(dt.date(int(year), int(month), int(day)))
        except ValueError:
            continue
    return found


def times_in(message: str) -> set[tuple[int, int]] | None:
    """Clock times written out; None when a word makes the time unreadable."""
    if VAGUE_TIME & set(normalize(message).split()):
        return None
    found = set()
    patterns = [
        r"(?<![\d.:])(\d{1,2}):(\d{2})(?![\d:])",  # 10:30
        r"(?<![\d.:])(\d{1,2})\.(\d{2})\s*(?:uhr|h)\b",  # 10.30 Uhr
        r"(?<![\d.:])(\d{1,2})()\s*(?:uhr|h)\b",  # 10 Uhr
        r"\b(?:um|bis|von|ab)\s+(\d{1,2})()(?![\d.:])",  # um 10
    ]
    text = unicodedata.normalize("NFKC", message).casefold()
    for pattern in patterns:
        for h, m in re.findall(pattern, text):
            hour, minute = int(h), int(m or 0)
            if hour <= 23 and minute <= 59:
                found.add((hour, minute))
    return found


def _instant(value, zone: ZoneInfo):
    """('date', date) or ('time', local datetime) for an ISO argument; None if unreadable."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return "date", dt.date.fromisoformat(value)
        except ValueError:
            return None
    try:
        moment = dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone(zone).replace(tzinfo=None)
    if moment.second or moment.microsecond:
        return None
    return "time", moment


def calendar_create(
    args: dict, message: str, sent_at: dt.datetime, rule: dict
) -> str | None:
    """None when every argument follows from Hugo's message and the rule, else why not."""
    allowed = set(rule["fields"])
    if not set(args) <= allowed:
        return f"fields {sorted(set(args) - allowed)} are not covered"
    if not {"calendar_id", "summary", "start"} <= set(args):
        return "calendar, title and start must be given"
    calendar = str(args["calendar_id"]).rstrip("/").rsplit("/", 1)[-1]
    if calendar not in rule["calendars"]:
        return "calendar is not on the operator's list"
    if not mentions(message, args["summary"]):
        return "the title is not in Hugo's words"
    if "location" in args and not mentions(message, args["location"]):
        return "the place is not in Hugo's words"
    zone = ZoneInfo(rule["timezone"])
    if args.get("timezone", rule["timezone"]) != rule["timezone"]:
        return "another timezone is not covered"
    local = sent_at.astimezone(zone)
    dates, times = dates_in(message, local.date()), times_in(message)
    start = _instant(args["start"], zone)
    end = _instant(args["end"], zone) if "end" in args else None
    if start is None or ("end" in args and end is None):
        return "start or end is not a plain ISO time"
    kind, value = start
    if kind == "date":
        if times != set():
            return "Hugo named a time, so an all-day event is not what he said"
        if value not in dates:
            return "the date is not in Hugo's words"
        if end and not (
            end[0] == "date"
            and end[1] - dt.timedelta(days=1) in dates | {value}
            and end[1] > value
        ):
            return "the end is not in Hugo's words"
        return None
    if not times:
        return "no clock time can be read from Hugo's words"
    if value.date() not in dates or (value.hour, value.minute) not in times:
        return "the date or time is not in Hugo's words"
    if value < local.replace(tzinfo=None) - dt.timedelta(minutes=5):
        return "the start lies in the past"
    if end and (
        end[0] != "time"
        or end[1].date() != value.date()
        or end[1] <= value
        or (end[1].hour, end[1].minute) not in times
    ):
        return "the end is not in Hugo's words"
    return None


CHECKS = {"calendar_create": calendar_create}


class DirectRequests:
    def __init__(self, cfg: dict):
        self.policy = cfg.get("direct_requests") or {}
        self.notes: dict[str, dict] = {}

    def note(
        self,
        *,
        message_id,
        session_key,
        source: dict,
        text: str,
        trusted: set,
        now: float,
    ):
        """Remember a message Hermes admitted from Hugo in his DM."""
        if not (
            self.policy.get("enable")
            and message_id
            and session_key
            and isinstance(text, str)
        ):
            return
        if source.get("user_id") not in trusted or source.get("chat_type") != "dm":
            return
        window = 60 * self.policy["window_minutes"]
        self.notes = {k: v for k, v in self.notes.items() if now - v["at"] < window}
        if len(self.notes) < 50:
            self.notes[message_id] = {
                "session_key": session_key,
                "user": source["user_id"],
                "text": text,
                "at": now,
            }

    def scope(
        self,
        tool: str,
        args: dict,
        turn,
        *,
        session_key: str,
        background: bool,
        now: float,
    ):
        """The noted request this call is proven to fall within, else None."""
        rule = (self.policy.get("tools") or {}).get(tool)
        if not (
            self.policy.get("enable") and rule and turn is not None and not background
        ):
            return None
        if getattr(turn, "internal", True) or not isinstance(args, dict):
            return None
        note = self.notes.get(getattr(turn, "message_id", None) or "")
        if note is None or now - note["at"] >= 60 * self.policy["window_minutes"]:
            return None
        # A steer from someone else clears the turn's user (gateway/session_context.py).
        if (
            getattr(turn, "user_id", None) != note["user"]
            or session_key != note["session_key"]
        ):
            return None
        sent = dt.datetime.fromtimestamp(note["at"], dt.UTC)
        if CHECKS[rule["check"]](args, note["text"], sent, rule) is not None:
            return None
        return turn.message_id
