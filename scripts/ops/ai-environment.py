"""Discover project test environments and explicitly prepare managed workspaces."""

import argparse
import json
import os
import re
import subprocess
from pathlib import Path

LOCKFILES = {
    "bun.lock": "bun",
    "bun.lockb": "bun",
    "npm-shrinkwrap.json": "npm",
    "package-lock.json": "npm",
    "pnpm-lock.yaml": "pnpm",
    "yarn.lock": "yarn",
}
JS_SUFFIXES = {".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"}
IGNORED_DIRS = {".git", ".venv", "node_modules", "vendor", "dist", "build"}
RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def project_root(value):
    root = Path(value).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"project path is not a directory: {root}")
    return root


def resolve_scope(root, value):
    scope = Path(value)
    path = (root / scope).resolve() if not scope.is_absolute() else scope.resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"scope leaves project: {value}")
    if not path.exists():
        raise ValueError(f"scope does not exist: {value}")
    return path


def safe_files(root, directory):
    for current, directories, filenames in os.walk(directory, followlinks=False):
        current_path = Path(current)
        directories[:] = sorted(
            name
            for name in directories
            if name not in IGNORED_DIRS
            and not (current_path / name).is_symlink()
            and (current_path / name).resolve().is_relative_to(root)
        )
        for filename in sorted(filenames):
            path = current_path / filename
            if (
                not path.is_symlink()
                and path.is_file()
                and path.resolve().is_relative_to(root)
            ):
                yield path


def selected_files(root, scopes):
    if not scopes:
        return list(safe_files(root, root))
    result = set()
    for value in scopes:
        target = resolve_scope(root, value)
        if target.is_file():
            result.add(target)
        else:
            result.update(safe_files(root, target))
        ancestor = target.parent
        while ancestor.is_relative_to(root):
            for name in {*LOCKFILES, "package.json", "flake.nix", "flake.lock"}:
                path = ancestor / name
                if (
                    not path.is_symlink()
                    and path.is_file()
                    and path.resolve().is_relative_to(root)
                ):
                    result.add(path)
            if ancestor == root:
                break
            ancestor = ancestor.parent
    return sorted(result)


def discover(root, scopes):
    files = selected_files(root, scopes)
    relative_names = {str(path.relative_to(root)) for path in files}
    root_names = {path.name for path in files if path.parent == root}
    package_files = [path for path in files if path.name == "package.json"]
    lockfiles = sorted({path.name for path in files if path.name in LOCKFILES})
    package_managers = sorted({LOCKFILES[name] for name in lockfiles})
    declared_managers = []
    for package in package_files:
        try:
            data = json.loads(package.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            continue
        manager = data.get("packageManager") if isinstance(data, dict) else None
        if isinstance(manager, str):
            name = manager.partition("@")[0]
            if name in {"npm", "pnpm", "yarn", "bun"}:
                declared_managers.append(name)
    managers = sorted(set(declared_managers) or set(package_managers))
    if not managers and package_files:
        managers = ["npm"]

    source_files = [path for path in files if path.name == "flake.nix"]
    declared_devshell = False
    for path in source_files:
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        if re.search(r"\bdevShells\b|\bdevShell\b", text):
            declared_devshell = True
            break
    has_flake_lock = "flake.lock" in root_names
    nix = {
        "flake": "flake.nix" in root_names,
        "lockfile": has_flake_lock,
        "devshell_declared": declared_devshell,
        "command": "nix develop" if declared_devshell else None,
    }
    return {
        "project": str(root),
        "scopes": scopes,
        "javascript": {
            "detected": bool(
                package_files
                or lockfiles
                or any(
                    Path(name).suffix.lower() in JS_SUFFIXES for name in relative_names
                )
            ),
            "package_files": sorted(
                str(path.relative_to(root)) for path in package_files
            ),
            "lockfiles": lockfiles,
            "package_managers": managers,
        },
        "nix": nix,
        "file_count": len(files),
    }


def prepare(report, run_id):
    if not RUN_ID.fullmatch(run_id):
        raise ValueError("run-id must be a safe identifier")
    if not report["javascript"]["detected"]:
        raise ValueError(
            "managed preparation is supported only for JavaScript projects"
        )
    completed = subprocess.run(
        ["t3code-test", "prepare", report["project"], "--run-id", run_id],
        capture_output=True,
        check=False,
        text=True,
    )
    if completed.returncode:
        detail = (
            completed.stderr.strip() or f"t3code-test exited {completed.returncode}"
        )
        raise RuntimeError(detail)
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError("t3code-test returned invalid JSON") from error


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    discover_parser = commands.add_parser("discover")
    discover_parser.add_argument("repo", type=Path)
    discover_parser.add_argument("--scope", action="append", default=[])
    discover_parser.add_argument("--json", action="store_true")
    prepare_parser = commands.add_parser("prepare")
    prepare_parser.add_argument("repo", type=Path)
    prepare_parser.add_argument("--run-id", required=True)
    args = parser.parse_args(argv)
    try:
        root = project_root(args.repo)
        scopes = args.scope if args.action == "discover" else []
        if scopes:
            for scope in scopes:
                resolve_scope(root, scope)
        report = discover(root, scopes)
        if args.action == "discover":
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2))
            else:
                js = report["javascript"]
                print(f"Project: {root}")
                print(f"JavaScript: {'yes' if js['detected'] else 'no'}")
                print(
                    f"Package managers: {', '.join(js['package_managers']) or 'none'}"
                )
                print(f"Lockfiles: {', '.join(js['lockfiles']) or 'none'}")
                print(
                    f"Nix devshell declared: {'yes' if report['nix']['devshell_declared'] else 'no'}"
                )
            return 0
        result = prepare(report, args.run_id)
        print(json.dumps(result, ensure_ascii=False))
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"ai-environment: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
