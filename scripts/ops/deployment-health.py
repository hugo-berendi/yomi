"""Bounded readiness checks after activation; never roll back database migrations."""

import argparse
import json
import subprocess
import sys
import time
from urllib.error import URLError
from urllib.request import urlopen


def probe(check, timeout):
    if "command" in check:
        subprocess.run(
            check["command"], check=True, timeout=timeout, capture_output=True
        )
        return
    with urlopen(check["url"], timeout=timeout) as response:
        if "json" in check:
            actual = json.load(response)
            if not isinstance(actual, dict) or any(
                actual.get(key) != value for key, value in check["json"].items()
            ):
                raise RuntimeError("application health response failed")


def wait_healthy(checks, timeout, interval):
    deadline = time.monotonic() + timeout
    while True:
        failures = []
        for check in checks:
            # No probe runs past the deadline, so a late pass cannot count.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                failures.append(f"{check['name']} (deadline)")
                continue
            try:
                probe(check, min(5, remaining))
            except (
                OSError,
                URLError,
                ValueError,
                RuntimeError,
                subprocess.SubprocessError,
            ) as error:
                # Only checks written to keep secrets out of stderr ask for it.
                reason = type(error).__name__
                if check.get("report") and getattr(error, "stderr", None):
                    reason = error.stderr.decode(errors="replace").strip()
                failures.append(f"{check['name']} ({reason})")
        if not failures:
            print(
                "Post-activation checks passed: " + ", ".join(c["name"] for c in checks)
            )
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            print(
                "Post-activation checks failed: " + ", ".join(failures), file=sys.stderr
            )
            return False
        time.sleep(min(interval, remaining))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checks")
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args()
    with open(args.checks) as handle:
        checks = json.load(handle)
    if not checks:
        parser.error("at least one readiness check is required")
    return 0 if wait_healthy(checks, args.timeout, 3) else 1


if __name__ == "__main__":
    sys.exit(main())
