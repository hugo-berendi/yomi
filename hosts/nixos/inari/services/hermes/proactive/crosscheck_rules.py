"""Pure rules for Ciel's mail/calendar cross-check: no network, no clock.

crosscheck.py fetches mail, calendar events and open commitments and hands them
here as plain dicts. Everything returned is a finding with source references,
a confidence and a stable fingerprint, so the caller can deduplicate.
"""

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# {{{ iCalendar


def unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def parse_line(line: str) -> tuple[str, dict, str]:
    head, _, value = line.partition(":")
    name, *params = head.split(";")
    return name.upper(), dict(p.split("=", 1) for p in params if "=" in p), value


def parse_time(value: str, params: dict, tz: ZoneInfo) -> tuple[datetime, bool, bool]:
    """Return (aware start, all_day, tz_uncertain)."""
    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
        d = datetime.strptime(value[:8], "%Y%m%d")
        return d.replace(tzinfo=tz), True, False
    if value.endswith("Z"):
        return (
            datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc),
            False,
            False,
        )
    naive = datetime.strptime(value, "%Y%m%dT%H%M%S")
    tzid = params.get("TZID", "").strip('"')
    if not tzid:
        return naive.replace(tzinfo=tz), False, False
    try:
        return naive.replace(tzinfo=ZoneInfo(tzid)), False, False
    except (ZoneInfoNotFoundError, ValueError):
        # Windows names such as "W. Europe Standard Time" from Outlook invites.
        return naive.replace(tzinfo=tz), False, True


@dataclass
class Event:
    uid: str
    summary: str
    start: datetime
    end: datetime
    all_day: bool = False
    status: str = ""
    sequence: int = 0
    transparent: bool = False
    method: str = ""
    tz_uncertain: bool = False
    source: str = ""  # cal:<calendar>/<uid> or mail:<folder>#uid=<n>
    calendar: str = ""


def parse_events(
    ics: str, tz: ZoneInfo, source: str = "", calendar: str = ""
) -> list[Event]:
    events: list[Event] = []
    method, current = "", None
    for line in unfold(ics):
        name, params, value = parse_line(line)
        if name == "METHOD":
            method = value.upper()
        elif name == "BEGIN" and value.upper() == "VEVENT":
            current = {"params": {}}
        elif name == "END" and value.upper() == "VEVENT" and current is not None:
            if "DTSTART" in current:
                events.append(build_event(current, method, tz, source, calendar))
            current = None
        elif current is not None and name not in current:
            current[name] = value
            current["params"][name] = params
    return events


def build_event(raw: dict, method: str, tz, source: str, calendar: str) -> Event:
    start, all_day, unsure = parse_time(raw["DTSTART"], raw["params"]["DTSTART"], tz)
    if "DTEND" in raw:
        end, _, unsure_end = parse_time(raw["DTEND"], raw["params"]["DTEND"], tz)
        unsure = unsure or unsure_end
    else:
        end = start + (timedelta(days=1) if all_day else timedelta(0))
    uid = raw.get("UID", "")
    return Event(
        uid=uid,
        summary=unescape(raw.get("SUMMARY", "")),
        start=start,
        end=end,
        all_day=all_day,
        status=raw.get("STATUS", "").upper(),
        sequence=int(raw.get("SEQUENCE", "0") or 0),
        transparent=raw.get("TRANSP", "").upper() == "TRANSPARENT",
        method=method,
        tz_uncertain=unsure,
        source=source or f"cal:{calendar}/{uid}",
        calendar=calendar,
    )


def unescape(value: str) -> str:
    return re.sub(r"\\([,;\\nN])", lambda m: "\n" if m[1] in "nN" else m[1], value)


# }}}

# {{{ Findings


@dataclass
class Finding:
    kind: str
    confidence: str  # high | medium | low
    summary: str
    refs: list[str]
    key: str  # what must change for the finding to be news again
    notes: list[str] = field(default_factory=list)

    @property
    def fingerprint(self) -> str:
        return f"{self.kind}|{'|'.join(sorted(self.refs))}|{self.key}"


def fmt(dt: datetime, tz: ZoneInfo, all_day: bool = False) -> str:
    local = dt.astimezone(tz)
    if all_day:
        return local.strftime("%a %Y-%m-%d (all day)")
    return local.strftime("%a %Y-%m-%d %H:%M %Z")


def check_invites(
    invites: list[Event], calendar: list[Event], tz, now: datetime
) -> list[Finding]:
    """Compare invitations found in mail with the calendar by UID."""
    by_uid: dict[str, list[Event]] = {}
    for ev in calendar:
        by_uid.setdefault(ev.uid, []).append(ev)
    findings = []
    for inv in invites:
        if inv.end < now:
            continue
        notes = (
            ["Invitation timezone unknown; read as local time."]
            if inv.tz_uncertain
            else []
        )
        known = by_uid.get(inv.uid, [])
        cancelled = inv.method == "CANCEL" or inv.status == "CANCELLED"
        if cancelled:
            live = [e for e in known if e.status != "CANCELLED"]
            if live:
                findings.append(
                    Finding(
                        "cancelled-still-in-calendar",
                        "high",
                        f"'{inv.summary}' on {fmt(inv.start, tz, inv.all_day)} was "
                        "cancelled by mail but is still in the calendar.",
                        [inv.source, *(e.source for e in live)],
                        f"seq={inv.sequence}",
                        notes,
                    )
                )
            continue
        if not known:
            if inv.method == "REQUEST":
                findings.append(
                    Finding(
                        "invite-not-in-calendar",
                        "medium",
                        f"Invitation '{inv.summary}' for {fmt(inv.start, tz, inv.all_day)} "
                        "is not in any calendar (not answered or not imported).",
                        [inv.source],
                        f"seq={inv.sequence}|{inv.start.isoformat()}",
                        notes,
                    )
                )
            continue
        # Recurring series: compare against the occurrence nearest the invite.
        nearest = min(known, key=lambda e: abs((e.start - inv.start).total_seconds()))
        if inv.sequence < nearest.sequence:
            continue  # an older invitation than what the calendar holds
        if nearest.start != inv.start or nearest.end != inv.end:
            findings.append(
                Finding(
                    "appointment-changed",
                    "high" if not inv.tz_uncertain else "medium",
                    f"'{inv.summary}': mail says {fmt(inv.start, tz, inv.all_day)}, "
                    f"calendar says {fmt(nearest.start, tz, nearest.all_day)}.",
                    [inv.source, nearest.source],
                    f"{inv.start.isoformat()}|{nearest.start.isoformat()}",
                    notes,
                )
            )
    return findings


def check_conflicts(events: list[Event], tz, now: datetime) -> list[Finding]:
    """Timed, busy events in different calendars or with different UIDs that overlap."""
    busy = sorted(
        (
            e
            for e in events
            if not e.all_day
            and not e.transparent
            and e.status != "CANCELLED"
            and e.end > now
            and e.end > e.start
        ),
        key=lambda e: e.start,
    )
    findings = []
    for i, a in enumerate(busy):
        for b in busy[i + 1 :]:
            if b.start >= a.end:
                break
            if a.uid == b.uid:
                continue
            # Lessons following each other in the timetable are one block.
            if a.calendar == b.calendar == "school":
                continue
            minutes = int((min(a.end, b.end) - b.start).total_seconds() // 60)
            findings.append(
                Finding(
                    "conflict",
                    "high" if minutes >= 15 else "medium",
                    f"'{a.summary}' ({a.calendar}, {fmt(a.start, tz)}) overlaps "
                    f"'{b.summary}' ({b.calendar}, {fmt(b.start, tz)}) by {minutes} min.",
                    [a.source, b.source],
                    f"{a.start.isoformat()}|{a.end.isoformat()}|{b.start.isoformat()}|{b.end.isoformat()}",
                )
            )
    return findings


CHANGE_WORDS = re.compile(
    r"\b(verschoben|verlegt|abgesagt|f[äa]llt aus|entf[äa]llt|ausfall|neuer termin|"
    r"terminänderung|raumänderung|vertretung|rescheduled|postponed|cancel+ed|moved to)\b",
    re.IGNORECASE,
)
DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(\d{2,4})?")


def mentioned_dates(text: str, today: date) -> set[date]:
    found = set()
    for d, m, y in DATE_RE.findall(text):
        year = int(y) + (2000 if y and len(y) == 2 else 0) if y else today.year
        try:
            day = date(year, int(m), int(d))
        except ValueError:
            continue
        if not y and day < today - timedelta(days=30):
            day = day.replace(year=year + 1)
        found.add(day)
    return found


def check_change_mentions(
    mails: list[dict], events: list[Event], tz, now: datetime, horizon: timedelta
) -> list[Finding]:
    """Mail without an invitation that talks about a change on a day with events."""
    today = now.astimezone(tz).date()
    findings = []
    for mail in mails:
        text = f"{mail['subject']}\n{mail.get('text', '')}"
        if mail.get("has_invite") or not CHANGE_WORDS.search(text):
            continue
        days = {
            d
            for d in mentioned_dates(text, today)
            if today <= d <= (now + horizon).astimezone(tz).date()
        }
        for day in sorted(days):
            same_day = [
                e
                for e in events
                if e.status != "CANCELLED" and e.start.astimezone(tz).date() == day
            ]
            if not same_day:
                continue
            words = {w.lower() for w in re.findall(r"\w{4,}", mail["subject"])}
            related = [
                e
                for e in same_day
                if words & {w.lower() for w in re.findall(r"\w{4,}", e.summary)}
            ]
            candidates = related or same_day
            findings.append(
                Finding(
                    "possible-change",
                    "medium" if related else "low",
                    f"Mail '{mail['subject']}' mentions a change on {day:%a %Y-%m-%d}; "
                    f"calendar has: {', '.join(e.summary for e in candidates[:3])}.",
                    [mail["ref"], *(e.source for e in candidates[:3])],
                    day.isoformat(),
                    ["Matched by keywords and date only; read the mail before acting."],
                )
            )
    return findings


NO_REPLY = re.compile(
    r"(no-?reply|do-?not-?reply|notification|mailer-daemon|newsletter)", re.I
)


def check_replies(
    mails: list[dict], replied_ids: set[str], now: datetime, after: timedelta
) -> list[Finding]:
    """Mail from a person, addressed to the pilot, older than `after`, with no answer."""
    findings = []
    for mail in mails:
        if (
            mail.get("answered")
            or mail.get("message_id") in replied_ids
            or NO_REPLY.search(mail.get("from", ""))
            or mail.get("list")
            or now - mail["date"] < after
        ):
            continue
        days = (now - mail["date"]).days
        findings.append(
            Finding(
                "reply-outstanding",
                "medium",
                f"No reply for {days} days to {mail['from']}: '{mail['subject']}'.",
                [mail["ref"]],
                mail.get("message_id", ""),
                ["Replies sent from another account or by phone are not visible."],
            )
        )
    return findings


def check_commitments(
    commitments: list[dict], tz, now: datetime, soon: timedelta
) -> list[Finding]:
    findings = []
    for c in commitments:
        due = c.get("due")
        if due is None or c.get("done") or due - now > soon:
            continue
        overdue = due < now
        findings.append(
            Finding(
                "commitment-overdue" if overdue else "commitment-due",
                "high",
                f"{'Overdue' if overdue else 'Due'} {fmt(due, tz)}: {c['title']}.",
                [c["ref"]],
                f"{due.isoformat()}|{overdue}",
            )
        )
    return findings


# }}}
