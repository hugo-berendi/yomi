"""Socket-activated systemd control with a fixed set of units and verbs."""

import json
import re
import subprocess
import sys
from pathlib import Path


def main():
    settings = json.loads(Path(sys.argv[1]).read_text())
    line = sys.stdin.readline(64)
    if not line.endswith("\n"):
        return
    fields = line.split()
    if len(fields) not in (2, 3):
        return
    verb, game, *invocation = fields
    if verb not in ("start", "stop") or game not in settings["games"]:
        return
    unit = settings["games"][game]
    if verb == "stop":
        if len(invocation) != 1 or not re.fullmatch(r"[a-f0-9]{32}", invocation[0]):
            return
        current = subprocess.run(
            [settings["systemctl"], "show", "-p", "InvocationID", "--value", unit],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=3,
        )
        if current.returncode or current.stdout.strip() != invocation[0]:
            return
    elif invocation:
        return
    result = subprocess.run(
        [settings["systemctl"], "--no-block", "--job-mode=fail", verb, unit],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        check=False,
        timeout=5,
    )
    sys.stdout.write("ok\n" if result.returncode == 0 else "error\n")


if __name__ == "__main__":
    main()
