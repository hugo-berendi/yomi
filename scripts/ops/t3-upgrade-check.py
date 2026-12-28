"""Check one T3 Code feature after a system upgrade, without credentials.

Works as root (nixos-upgrade) and as the pilot: processes are found through the
unit's cgroup, so no connection to the pilot's user manager is needed.
"""

import argparse
import json
import os
import re
import shlex
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

UNIT = "t3code-web.service"
TIMEOUT = 3
CHUNK = 256 * 1024
MEMORY_TOOLS = (b"t3_memory_list", b"t3_memory_put", b"t3_memory_delete")


class Failure(Exception):
    pass


def fetch(url):
    try:
        with urlopen(url, timeout=TIMEOUT) as response:
            return response.status, response.read()
    except HTTPError as error:
        with error:
            return error.code, error.read()


def unit_processes(args):
    pattern = f"user.slice/user-*.slice/user@*.service/app.slice/{UNIT}/cgroup.procs"
    pids = [
        pid
        for procs in Path(args.cgroup_root).glob(pattern)
        for pid in procs.read_text().split()
    ]
    if not pids:
        raise Failure(f"{UNIT} is not running")
    return [Path(args.proc) / pid for pid in pids]


def check_version(args):
    status, body = fetch(args.url + "/.well-known/t3/environment")
    actual = json.loads(body).get("serverVersion") if status == 200 else None
    if actual != args.version:
        raise Failure(
            f"server reports {actual} (HTTP {status}), system packages {args.version}"
        )


def check_build(args):
    """The running sandbox must be the one the configured wrapper would start."""
    executable = shlex.split(args.exec_start)[0]
    found = re.search(
        rb"/nix/store/[^\s\"']+-container-init", Path(executable).read_bytes()
    )
    if not found:
        raise Failure(f"cannot identify the build started by {executable}")
    for process in unit_processes(args):
        try:
            if found[0] in (process / "cmdline").read_bytes().split(b"\0"):
                return
        except OSError:
            continue
    raise Failure("the running process is an older build; restart " + UNIT)


def missing_from(path, needles):
    """Return the needles absent from a file too large to load whole."""
    missing = list(needles)
    overlap = max(map(len, needles)) - 1
    tail = b""
    with path.open("rb", buffering=0) as file:
        while missing and (chunk := file.read(CHUNK)):
            # Keep the previous end: a needle may span two chunks.
            window = tail + chunk
            missing = [needle for needle in missing if needle not in window]
            tail = window[-overlap:]
    return missing


def check_memory(args):
    for process in unit_processes(args):
        try:
            # The sandbox and provider processes are not the server.
            if Path(os.readlink(process / "exe")).name != "t3":
                continue
            if b"serve" not in (process / "cmdline").read_bytes().split(b"\0"):
                continue
            environment = (process / "environ").read_bytes().split(b"\0")
            missing = missing_from(process / "exe", MEMORY_TOOLS)
        except OSError:
            # The sandbox launcher refuses inspection by anyone but root.
            continue
        # Never print the environment: it may hold secrets.
        if b"T3CODE_MEMORY_ENABLED=false" in environment:
            raise Failure("memory is disabled in the running server")
        if missing:
            raise Failure("running server lacks " + b", ".join(missing).decode())
        return
    raise Failure("no t3 server process found")


def check_dashboard(args):
    # Unknown paths get the web client with 200, so an auth refusal proves the route.
    status, body = fetch(args.url + "/api/yomi/agent-performance")
    try:
        code = json.loads(body).get("code")
    except (ValueError, AttributeError):
        code = None
    if status != 401 or code != "auth_invalid":
        raise Failure(f"expected an auth refusal, got HTTP {status}")


def check_client(args):
    status, page = fetch(args.url + "/")
    pending = re.findall(rb'"/?(assets/[\w.-]+\.js)"', page)
    seen = set()
    # The entry script names every lazy route chunk; the dashboard is on usage.
    while pending:
        name = pending.pop(0).decode()
        if name in seen:
            continue
        seen.add(name)
        status, script = fetch(f"{args.url}/{name}")
        if "_chat.usage-" in name:
            if b"group/agent-performance" in script:
                return
            break
        names = re.findall(rb"(assets/[\w.-]+\.js)", script)
        usage = [found for found in names if b"_chat.usage-" in found]
        if usage:
            pending = usage[:1]
        elif len(seen) == 1:
            pending += names[:5]
    raise Failure("served web client lacks the agent performance panel")


def check_override(args):
    home = Path(args.home)
    stale = []
    for base in (".config/systemd/user", ".config/systemd/user.control"):
        unit = home / base / UNIT
        if unit.exists() or unit.is_symlink():
            stale.append(unit)
        stale += sorted((home / base / f"{UNIT}.d").glob("*.conf"))
    stale += sorted((home / ".local/share/systemd/user" / f"{UNIT}.d").glob("*.conf"))
    if stale:
        raise Failure("local override of " + UNIT + ": " + ", ".join(map(str, stale)))


FEATURES = {
    "version": check_version,
    "build": check_build,
    "memory": check_memory,
    "dashboard": check_dashboard,
    "client": check_client,
    "override": check_override,
}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("feature", choices=FEATURES)
    parser.add_argument("--url")
    parser.add_argument("--version")
    parser.add_argument("--exec-start")
    parser.add_argument("--home")
    parser.add_argument("--proc", default="/proc")
    parser.add_argument("--cgroup-root", default="/sys/fs/cgroup")
    args = parser.parse_args(argv)
    try:
        FEATURES[args.feature](args)
    except (Failure, OSError, ValueError) as error:
        print(f"T3 Code {args.feature}: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
