"""Send the morning report: today's calendar, then the last 24 hours of inari.

Collects facts from Prometheus and Loki, lets a language model connect them,
and publishes the result to ntfy. The calendar, the tasks, the lights and the open alerts
come from the data itself, so the report still says something when the model
fails.

Environment: PROMETHEUS_URL, LOKI_URL, PROXY_URL, MODEL, NTFY_URL,
NTFY_TOPIC, optional NTFY_TOKEN, and PROXY_KEY_FILE. CALDAV_URL, CALDAV_USER
and CALDAV_PASSWORD_FILE add the calendar, TODOIST_TOKEN_FILE the tasks due.
With --print the report goes to stdout instead of ntfy.
"""

import json
import os
import signal
import sys
import time
from datetime import datetime
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from agenda import agenda  # noqa: E402
from todoist import tasks  # noqa: E402

AREAS = {
    "power": "Strom",
    "storage": "Speicher",
    "backups": "Backups",
    "services": "Dienste",
    "network": "Netz",
    "hosts": "Hosts",
}
MARKS = {0: "✓", 1: "!", 2: "✗"}

# systemd stops the unit after TimeoutStartSec=5m, and then nothing is sent.
# Every request gets what is left of TIME_LIMIT, which keeps a margin for
# Python's start; queries and summary stop DELIVERY_SECONDS early so the push
# still goes out. The summary is optional: with less than MIN_SUMMARY_SECONDS
# left the report goes without it.
TIME_LIMIT = 280
DELIVERY_SECONDS = 30
MIN_SUMMARY_SECONDS = 15
MAX_OPEN_ALERTS = 5

# name -> (query, label that names each series, or None for a single value)
PROMETHEUS = {
    "area_status": ("yomi:area_status", "area"),
    # Open warnings are pushed once; after that they are listed here.
    "open_alert_hours": (
        "(time() - yomi_alert_open_since_seconds) / 3600",
        "service,title",
    ),
    "power_watts_now": ("yomi:ups_power_watts", None),
    "power_watts_avg_24h": ("avg_over_time(yomi:ups_power_watts[24h])", None),
    "power_watts_max_24h": ("max_over_time(yomi:ups_power_watts[24h])", None),
    "cost_eur_per_month": ("yomi:ups_cost_eur_per_month", None),
    "on_battery_24h": (
        'max_over_time(network_ups_tools_ups_status{flag="OB"}[24h])',
        None,
    ),
    "reboots_24h": ("changes(node_boot_time_seconds[24h])", None),
    "pool_capacity_percent": ("yomi_zfs_pool_capacity_percent", "pool"),
    "pool_days_until_full": ("yomi:zfs_pool_days_until_full", "pool"),
    "backup_age_hours": (
        'max by (host, backup) ((time() - yomi_restic_last_success_timestamp_seconds{backup=~"data|state|offsite"}) / 3600)',
        "host,backup",
    ),
    "endpoints_down": ("gatus_results_endpoint_success == 0", "name"),
    "failed_units": ('systemd_unit_state{state="failed"} == 1', "name"),
    "ping_loss_avg_24h": ("avg_over_time(yomi:network_loss_ratio[24h])", "target"),
    "ebisu_tcp_443_reachable": (
        'gatus_results_endpoint_success{group="Infrastructure",name="ebisu"}',
        None,
    ),
    "latency_max_24h_seconds": (
        "max_over_time(yomi:network_latency_seconds[24h])",
        "target",
    ),
    "dns_queries_24h": ("yomi_adguard_dns_queries", None),
    "dns_blocked_ratio": ("yomi:dns_blocked_ratio", None),
    "dns_answer_seconds": ("yomi_adguard_processing_seconds", None),
    "cpu_cores_avg_24h_top": (
        "topk(5, avg_over_time(yomi:service_cpu_cores[24h]))",
        "service",
    ),
    "memory_bytes_top": ("topk(5, yomi:service_memory_bytes)", "service"),
    "memory_growth_bytes_per_day_top": (
        "topk(3, deriv(yomi:service_memory_bytes[24h]) * 86400 > 0)",
        "service",
    ),
    "power_watts_estimate_top": (
        "topk(5, avg_over_time(yomi:service_power_watts_estimate[24h]))",
        "service",
    ),
    "temperature_max_24h_celsius": (
        "max_over_time(max(node_hwmon_temp_celsius)[24h:5m])",
        None,
    ),
    "disk_temperature_max_24h_celsius": (
        'max_over_time(max(smartctl_device_temperature{temperature_type="current"})[24h:5m])',
        None,
    ),
    "memory_available_ratio": (
        "min(node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)",
        None,
    ),
}
LOKI = {
    "error_log_lines_24h_top": (
        # Docker maps stderr to error even for Loguru INFO and PostgreSQL LOG.
        'topk(5, sum by (unit) (count_over_time({level="error"} '
        r"!~ `^(\[INFO\]-|[0-9-]+ [0-9:.]+ (\| INFO +\||[^ ]+ \[[0-9]+\] LOG:  checkpoint (starting|complete):))` [24h])))",
        "unit",
    ),
    "switches_24h": (
        'sum(count_over_time({unit="nixos-rebuild-switch-to-configuration.service"} '
        '|= "finished switching to system configuration" [24h])) or vector(0)',
        None,
    ),
}

INSTRUCTIONS = """\
Du schreibst den morgendlichen Lagebericht für Hugos Homeserver inari. Du
bekommst Messwerte der letzten 24 Stunden als JSON. area_status ist je Bereich
0 (gut), 1 (Achtung) oder 2 (Störung).

Schreibe auf Deutsch höchstens 6 kurze Zeilen für eine Push-Nachricht, ohne
Markdown und ohne Anrede. Das Wichtigste zuerst. Verknüpfe Werte, die
zusammenhängen, zum Beispiel einen Neustart mit fehlgeschlagenen Diensten,
Last mit Stromverbrauch, Paketverlust nur ins Internet und nicht zur Fritzbox,
wachsenden RAM eines Dienstes mit seinen Fehlerzeilen. Nenne konkrete Zahlen
und, wenn etwas zu tun ist, den nächsten Schritt. Behaupte nichts, was nicht
in den Daten steht; fehlende Werte heißen nur, dass es keine Daten gibt. Ist
alles in Ordnung, sag das in einem Satz und nenne Verbrauch und Kosten.
open_alert_hours steht schon über deinem Text: zähle die Meldungen nicht auf,
nenne nur Ursache oder nächsten Schritt.
Ping-Verlust allein belegt keinen Ausfall von ebisu. Beachte den TCP-Test.
Bei ausgefallenem amaterasu-backup-metrics sind die Backup-Zeitstempel veraltet."""


class Deadline:
    def __init__(self, seconds: float, clock=time.monotonic):
        self.clock = clock
        self.end = clock() + seconds

    def left(self, reserve: float = 0) -> float:
        return self.end - reserve - self.clock()


def _expire(_signum, _frame):
    raise TimeoutError("Zeitlimit erreicht")


def bounded(seconds: float, function, *args):
    """function(*args, timeout=seconds), stopped after seconds in total.

    urlopen's timeout applies to each read, so a server that answers slowly
    but steadily would outlast it on its own.
    """
    signal.signal(signal.SIGALRM, _expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        return function(*args, timeout=seconds)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def get_json(url: str, timeout: float) -> dict:
    with urlopen(url, timeout=timeout) as response:
        return json.load(response)


def collect(base: str, queries: dict, deadline: Deadline) -> dict:
    facts = {}
    for name, (query, by) in queries.items():
        seconds = min(30, deadline.left(DELIVERY_SECONDS))
        if seconds < 1:
            facts[name] = "Abfrage übersprungen: Zeitlimit"
            continue
        try:
            url = f"{base}/query?{urlencode({'query': query})}"
            result = bounded(seconds, get_json, url)["data"]["result"]
        except (OSError, ValueError, KeyError) as error:
            facts[name] = f"Abfrage fehlgeschlagen: {error}"
            continue
        values = [
            (series["metric"], round(float(series["value"][1]), 3)) for series in result
        ]
        if by is None:
            facts[name] = values[0][1] if values else None
        else:
            keys = by.split(",")
            facts[name] = {"/".join(m.get(k, "?") for k in keys): v for m, v in values}
    return facts


def lights(facts: dict) -> str:
    status = facts.get("area_status")
    if not isinstance(status, dict):
        return "Ampeln: keine Daten"
    return " · ".join(
        f"{title} {MARKS.get(int(status[area]), '?') if area in status else '–'}"
        for area, title in AREAS.items()
    )


def open_alerts(facts: dict) -> list[str]:
    alerts = facts.get("open_alert_hours")
    if not isinstance(alerts, dict) or not alerts:
        return []
    # Newest first: the old ones have been seen.
    ordered = sorted(alerts.items(), key=lambda alert: alert[1])
    lines = [
        f"• {name.replace('/', ': ', 1)} (seit {age(hours)})"
        for name, hours in ordered[:MAX_OPEN_ALERTS]
    ]
    if len(ordered) > MAX_OPEN_ALERTS:
        lines.append(f"• und {len(ordered) - MAX_OPEN_ALERTS} weitere im Lagebild")
    return [f"Offen: {len(ordered)}", *lines]


def age(hours: float) -> str:
    return f"{hours / 24:.0f} T." if hours >= 48 else f"{hours:.0f} h"


def today(env: dict, deadline: Deadline) -> list[str]:
    if not env.get("CALDAV_URL"):
        return []
    try:
        with open(env["CALDAV_PASSWORD_FILE"], encoding="utf-8") as handle:
            password = handle.read().strip()
        now = datetime.now(ZoneInfo("Europe/Berlin"))
        seconds = max(1, min(20, deadline.left(DELIVERY_SECONDS)))
        return [
            bounded(
                seconds, agenda, env["CALDAV_URL"], env["CALDAV_USER"], password, now
            )
        ]
    # ParseError is a SyntaxError. The report must go out in any case.
    except (OSError, ValueError, KeyError, SyntaxError) as error:
        print(f"calendar: {type(error).__name__}", file=sys.stderr)
        return ["Heute: Kalender nicht lesbar"]


def due_tasks(env: dict, deadline: Deadline) -> list[str]:
    if not env.get("TODOIST_TOKEN_FILE"):
        return []
    try:
        with open(env["TODOIST_TOKEN_FILE"], encoding="utf-8") as handle:
            token = handle.read().strip()
        now = datetime.now(ZoneInfo("Europe/Berlin"))
        seconds = max(1, min(20, deadline.left(DELIVERY_SECONDS)))
        return bounded(seconds, tasks, token, now)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"todoist: {type(error).__name__}", file=sys.stderr)
        return ["Aufgaben: Todoist nicht lesbar"]


def summarize(facts: dict, env: dict, timeout: float) -> str:
    with open(env["PROXY_KEY_FILE"], encoding="utf-8") as handle:
        key = handle.read().strip()
    body = {
        "model": env["MODEL"],
        "messages": [
            {"role": "system", "content": INSTRUCTIONS},
            {"role": "user", "content": json.dumps(facts, ensure_ascii=False)},
        ],
    }
    request = Request(
        f"{env['PROXY_URL']}/v1/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=timeout) as response:
        return json.load(response)["choices"][0]["message"]["content"].strip()


def publish(env: dict, title: str, message: str, priority: int, timeout: float) -> None:
    headers = {"Title": title, "Priority": str(priority), "Tags": "bar_chart"}
    if env.get("NTFY_TOKEN"):
        headers["Authorization"] = f"Bearer {env['NTFY_TOKEN']}"
    request = Request(
        f"{env['NTFY_URL']}/{quote(env['NTFY_TOPIC'], safe='')}",
        data=message.encode(),
        headers=headers,
        method="POST",
    )
    with urlopen(request, timeout=timeout):
        pass


def main(deadline: Deadline | None = None) -> None:
    env = os.environ
    deadline = deadline or Deadline(TIME_LIMIT)
    head = today(env, deadline) + due_tasks(env, deadline)
    facts = collect(f"{env['PROMETHEUS_URL']}/api/v1", PROMETHEUS, deadline)
    facts |= collect(f"{env['LOKI_URL']}/loki/api/v1", LOKI, deadline)
    seconds = min(180, deadline.left(DELIVERY_SECONDS))
    if seconds < MIN_SUMMARY_SECONDS:
        summary = "Keine KI-Zusammenfassung (Zeitlimit). Details im Lagebild."
    else:
        try:
            summary = bounded(seconds, summarize, facts, env)
        except (OSError, ValueError, KeyError, IndexError) as error:
            summary = f"Keine KI-Zusammenfassung ({error}). Details im Lagebild."
    message = "\n".join([*head, lights(facts), *open_alerts(facts), summary])
    status = facts.get("area_status")
    worst = max(status.values(), default=0) if isinstance(status, dict) else 0
    if "--print" in sys.argv:
        print(message)
        return
    # Low priority unless something is red; alerts carry the urgent news.
    seconds = max(1, min(DELIVERY_SECONDS, deadline.left()))
    priority = 3 if worst >= 2 else 2
    bounded(seconds, publish, env, "Guten Morgen", message, priority)


if __name__ == "__main__":
    main()
