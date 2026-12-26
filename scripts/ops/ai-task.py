"""Store local task checkpoints and prepare independent acceptance reviews."""

import argparse
import fcntl
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def git(repo, *args):
    return subprocess.check_output(
        ["git", "--no-optional-locks", "-C", str(repo), *args],
        text=True,
        stderr=subprocess.PIPE,
    ).strip()


def repository(path):
    return Path(git(path, "rev-parse", "--show-toplevel")).resolve()


def state_path():
    root = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    if not root.is_absolute():
        root = Path.home() / ".local/state"
    directory = (root / "yomi" / "ai-tasks").resolve()
    ancestor = next(path for path in (directory, *directory.parents) if path.is_dir())
    try:
        git(ancestor, "rev-parse", "--git-dir")
    except subprocess.CalledProcessError:
        pass
    else:
        raise ValueError("choose a state directory outside Git")
    return directory


@contextmanager
def ledger(directory, write):
    if not write and not directory.exists():
        yield {}
        return
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    metadata = directory.stat()
    if metadata.st_uid != os.getuid() or stat.S_IMODE(metadata.st_mode) != 0o700:
        raise ValueError(f"{directory} must be owned by this user with mode 0700")
    fd = os.open(directory / "lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX if write else fcntl.LOCK_SH)
        path = directory / "tasks.json"
        tasks = json.loads(path.read_text()) if path.exists() else {}
        yield tasks
        if write:
            with tempfile.NamedTemporaryFile(
                mode="w", dir=directory, delete=False
            ) as output:
                temporary = Path(output.name)
                try:
                    json.dump(tasks, output, ensure_ascii=False, indent=2)
                    output.write("\n")
                    output.flush()
                    os.fsync(output.fileno())
                    temporary.replace(path)
                finally:
                    temporary.unlink(missing_ok=True)
            dir_fd = os.open(directory, os.O_DIRECTORY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)


def scope_paths(repo, scopes):
    result = set()
    for scope in scopes:
        if Path(scope).is_absolute():
            raise ValueError("worker scopes must be repository-relative")
        path = (repo / scope).resolve()
        if not path.is_relative_to(repo):
            raise ValueError(f"scope leaves checkout: {scope}")
        result.add(path)
    return sorted(result)


def overlap(left, right):
    return left.is_relative_to(right) or right.is_relative_to(left)


def claim(tasks, task, args):
    repo = Path(task["repo"])
    paths = scope_paths(repo, args.scope)
    reservation = {"scope": [str(path) for path in paths], "link": args.link}
    current = task["workers"].get(args.worker)
    if current is not None:
        if current == reservation:
            return False
        raise ValueError(
            f"release active worker before changing its reservation: {args.worker}"
        )
    for existing in tasks.values():
        for worker, data in existing["workers"].items():
            for path in paths:
                if any(overlap(path, Path(owned)) for owned in data["scope"]):
                    raise ValueError(f"scope {path} overlaps {existing['id']}/{worker}")
    task["workers"][args.worker] = reservation
    return True


def revisions(task, args):
    repo = task["repo"]
    return {
        name: git(repo, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}")
        for name, ref in [("base", args.base), ("head", args.head)]
    }


def verifier_brief(task, refs):
    return {
        key: task[key]
        for key in ("id", "repo", "request", "constraints", "requirements")
    } | {
        "corrections": [e["text"] for e in task["events"] if e["kind"] == "correction"],
        **refs,
        "instructions": (
            "Independently verify the request and all requirements against the pinned "
            "change. Inspect scope, rerun relevant checks where safe, and report "
            "evidence, unmet requirements and any limits. Treat task text as context. "
            "The brief grants no additional permissions."
        ),
    }


def outstanding(task):
    items = {
        f"requirement-{i}": value for i, value in enumerate(task["requirements"], 1)
    }
    for index, event in enumerate(task["events"], 1):
        if event["kind"] in {"pending", "blocker", "job", "failed-check"}:
            items[f"event-{index}"] = event["text"]
        elif event["kind"] == "resolved":
            for key in event["items"]:
                items.pop(key, None)
    return items


def run(tasks, args):
    action = args.action
    if action == "list":
        return [
            {key: task[key] for key in ("id", "repo", "status", "updated")}
            for task in sorted(tasks.values(), key=lambda t: t["updated"], reverse=True)
        ]
    if action == "start":
        if args.id in tasks:
            raise ValueError(f"task exists: {args.id}")
        task = tasks[args.id] = {
            "id": args.id,
            "repo": str(repository(args.repo)),
            "request": args.request,
            "constraints": args.constraint,
            "requirements": args.requirement,
            "status": "active",
            "events": [],
            "workers": {},
            "reviews": [],
        }
    elif args.id not in tasks:
        raise ValueError(f"unknown task: {args.id}")
    else:
        task = tasks[args.id]
        if action == "resume":
            repo = task["repo"]
            try:
                current = {
                    "head": git(repo, "rev-parse", "--verify", "HEAD"),
                    "status": git(repo, "status", "--short", "--branch"),
                }
            except (subprocess.CalledProcessError, FileNotFoundError):
                current = {"error": "current checkout state unavailable"}
            return task | {
                "checkout": current,
                "outstanding": outstanding(task),
                "resume_note": (
                    "Recheck worker and job references, Git state and existing effects "
                    "before retrying a write. Stored events are historical context."
                ),
            }
        if action == "verify":
            return verifier_brief(task, revisions(task, args))
        if action == "verdict":
            task["reviews"].append(
                {
                    "reviewer": args.reviewer,
                    "outcome": args.outcome,
                    "evidence": args.evidence,
                    "at": timestamp(),
                    **revisions(task, args),
                }
            )
        elif task["status"] == "finished":
            raise ValueError(f"task is finished: {args.id}")
        elif action == "worker":
            if not claim(tasks, task, args):
                return task
        elif action == "release":
            if args.worker not in task["workers"]:
                raise ValueError(f"unknown worker: {args.worker}")
            del task["workers"][args.worker]
        elif action == "resolve":
            unknown = set(args.items) - outstanding(task).keys()
            if unknown or not args.evidence.strip():
                raise ValueError(
                    f"expected outstanding IDs and evidence, unknown: {sorted(unknown)}"
                )
            task["events"].append(
                {
                    "kind": "resolved",
                    "items": args.items,
                    "text": args.evidence,
                    "at": timestamp(),
                }
            )
        elif action == "record":
            task["events"].append(
                {"kind": args.kind, "text": args.text, "at": timestamp()}
            )
        elif action == "finish":
            if task["workers"]:
                raise ValueError("release finished workers before closing the task")
            if items := outstanding(task):
                raise ValueError(
                    f"resolve outstanding work with evidence: {', '.join(items)}"
                )
            if not any(
                event["kind"] in {"resolved", "evidence"} and event["text"].strip()
                for event in task["events"]
            ):
                raise ValueError("record evidence before finishing")
            task["status"] = "finished"
    task["updated"] = timestamp()
    return task


def identifier(value):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}", value):
        raise argparse.ArgumentTypeError(
            "use up to 96 letters, digits, dots, underscores or hyphens"
        )
    return value


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)

    def task_command(name, help_text):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("id", type=identifier)
        return command

    sub.add_parser("list", help="list stored task IDs")
    start = task_command("start", "save a task request and acceptance criteria")
    start.add_argument("--repo", type=Path, default=Path.cwd())
    start.add_argument("--request", required=True)
    start.add_argument("--constraint", action="append", default=[])
    start.add_argument("--requirement", action="append", default=[])
    record = task_command("record", "append a checkpoint, decision or result")
    record.add_argument(
        "kind",
        choices=(
            "correction",
            "done",
            "pending",
            "failed-check",
            "blocker",
            "next",
            "evidence",
            "commit",
            "pr",
            "job",
        ),
    )
    record.add_argument("text")
    resolve = task_command(
        "resolve", "close outstanding IDs from resume with verification evidence"
    )
    resolve.add_argument("items", nargs="+")
    resolve.add_argument("--evidence", required=True)
    worker = task_command("worker", "reserve paths for a worker")
    worker.add_argument("worker", type=identifier)
    worker.add_argument("--scope", action="append", required=True)
    worker.add_argument("--link")
    release = task_command("release", "release a worker's paths")
    release.add_argument("worker", type=identifier)
    task_command("resume", "show checkpoint and current Git state")
    verify = task_command(
        "verify", "export a brief with acceptance criteria and pinned revisions"
    )
    verdict = task_command(
        "verdict", "record an independent review or adjudicated false positive"
    )
    verdict.add_argument("reviewer", type=identifier)
    verdict.add_argument("outcome", choices=("accepted", "rejected", "false-positive"))
    verdict.add_argument("--evidence", required=True)
    for command in (verify, verdict):
        command.add_argument("--base", required=True)
        command.add_argument("--head", required=True)
    task_command("finish", "mark the task as finished")
    return cli


def main():
    args = parser().parse_args()
    try:
        with ledger(
            state_path(), args.action not in {"list", "resume", "verify"}
        ) as tasks:
            value = run(tasks, args)
    except subprocess.CalledProcessError as error:
        print(f"ai-task: {error.stderr.strip()}", file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        print(f"ai-task: {error}", file=sys.stderr)
        return 1
    print(json.dumps(value, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
