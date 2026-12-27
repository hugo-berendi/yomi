"""One-shot update of the running Inari T3 user service after a quiet period."""

import argparse
import os
import shlex
import sqlite3
import subprocess
import time
import urllib.error
import urllib.request
from contextlib import closing, suppress
from pathlib import Path

UNIT = "t3code-web.service"
SYSTEM = Path("/etc/systemd/user") / UNIT


def idle(db):
    return not db.execute(
        """SELECT 1 FROM orchestration_v2_projection_runs
        WHERE status NOT IN ('completed','cancelled','failed','interrupted')
           OR status IS NULL OR julianday(completed_at) > julianday('now','-2 minutes')
        LIMIT 1"""
    ).fetchone()


def command(unit):
    lines = [
        line for line in unit.read_text().splitlines() if line.startswith("ExecStart=")
    ]
    if len(lines) != 1:
        raise ValueError("Expected one T3 start command")
    return shlex.split(lines[0].removeprefix("ExecStart="))


def ctl(*args):
    return subprocess.check_output(["systemctl", "--user", *args], text=True).strip()


def ready():
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            "http://127.0.0.1:8501/api/yomi/agent-performance", timeout=3
        ):
            return False
    except urllib.error.HTTPError as error:
        return error.code == 401
    except OSError:
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("unit", type=Path)
    parser.add_argument("--previous", required=True)
    args = parser.parse_args()
    prior = SYSTEM.resolve(strict=True)
    old = command(prior)
    new = command(args.unit)
    if (
        old[0] != args.previous
        or old[1:] != new[1:]
        or not new[0].startswith("/nix/store/")
        or not Path(new[0]).is_file()
        or not args.unit.resolve(strict=True).is_relative_to("/nix/store")
    ):
        raise ValueError("Service changed or command mismatch")
    if ctl("show", UNIT, "-p", "DropInPaths", "--value"):
        raise ValueError("Existing overrides require review")
    path = Path.home() / ".t3/userdata/statev2.sqlite"
    override = (
        Path(os.environ["XDG_RUNTIME_DIR"])
        / "systemd/user"
        / (UNIT + ".d")
        / "90-yomi-once.conf"
    )
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=10)
    ) as db:
        while not idle(db):
            time.sleep(30)
        if (
            SYSTEM.resolve() != prior
            or ready()
            or ctl("is-active", UNIT) != "active"
            or ctl("show", UNIT, "-p", "DropInPaths", "--value")
            or old[0] not in ctl("show", UNIT, "-p", "ExecStart", "--value")
        ):
            return
        override.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with override.open("x") as f:
            f.write(
                "[Service]\nExecStart=\n"
                + next(
                    line
                    for line in args.unit.read_text().splitlines()
                    if line.startswith("ExecStart=")
                )
                + "\n"
            )
        try:
            ctl("daemon-reload")
            if (
                new[0] not in ctl("show", UNIT, "-p", "ExecStart", "--value")
                or SYSTEM.resolve() != prior
                or not idle(db)
            ):
                raise RuntimeError("Handover conditions changed")
            # A failed start must still reach the rollback below.
            with suppress(subprocess.CalledProcessError):
                ctl("restart", UNIT)
            for _ in range(45):
                if ready():
                    print("Updated T3 service passed the authenticated-route probe")
                    return
                time.sleep(2)
        finally:
            override.unlink()
            ctl("daemon-reload")
        if idle(db) and SYSTEM.resolve() == prior:
            ctl("restart", UNIT)
        raise RuntimeError("Updated T3 failed readiness")


if __name__ == "__main__":
    main()
