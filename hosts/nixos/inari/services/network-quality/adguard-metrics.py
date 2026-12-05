"""Write AdGuard Home's DNS statistics as node-exporter textfile metrics.

Usage: adguard-metrics.py <adguard base url> <output .prom file>

AdGuard reports totals over its statistics window (24 hours on inari), so
the counts are gauges, not counters.
"""

import json
import os
import sys
import time
import urllib.request


def label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def render(stats: dict, now: float) -> str:
    lines = []

    def gauge(name: str, help_text: str, samples: list[tuple[str, float]]) -> None:
        lines.append(f"# HELP {name} {help_text}")
        lines.append(f"# TYPE {name} gauge")
        lines.extend(f"{name}{labels} {value}" for labels, value in samples)

    gauge(
        "yomi_adguard_dns_queries",
        "DNS queries in the statistics window.",
        [("", stats["num_dns_queries"])],
    )
    gauge(
        "yomi_adguard_dns_blocked",
        "Queries blocked by filter lists in the statistics window.",
        [("", stats["num_blocked_filtering"])],
    )
    gauge(
        "yomi_adguard_processing_seconds",
        "Average time AdGuard took to answer a query.",
        [("", stats["avg_processing_time"])],
    )
    upstream_time = [
        (f'{{upstream="{label(upstream)}"}}', seconds)
        for entry in stats["top_upstreams_avg_time"]
        for upstream, seconds in entry.items()
    ]
    gauge(
        "yomi_adguard_upstream_seconds",
        "Average response time of each upstream resolver.",
        upstream_time,
    )
    upstream_responses = [
        (f'{{upstream="{label(upstream)}"}}', count)
        for entry in stats["top_upstreams_responses"]
        for upstream, count in entry.items()
    ]
    gauge(
        "yomi_adguard_upstream_responses",
        "Responses from each upstream resolver in the window.",
        upstream_responses,
    )
    gauge(
        "yomi_adguard_last_success_timestamp_seconds",
        "When these statistics were read.",
        [("", now)],
    )
    return "\n".join(lines) + "\n"


def main() -> None:
    base_url, output = sys.argv[1], sys.argv[2]
    with urllib.request.urlopen(f"{base_url}/control/stats", timeout=10) as response:
        stats = json.load(response)
    tmp = f"{output}.tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(render(stats, time.time()))
    os.replace(tmp, output)


if __name__ == "__main__":
    main()
