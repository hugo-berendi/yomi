"""Discover project test environments and verify preparation in a disposable Hako VM."""

import argparse
import hashlib
import io
import json
import os
import re
import shlex
import subprocess
import tarfile
import tempfile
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


SECRET_NAME = re.compile(
    r"(?i)(?:^|/)(?:\.ssh|\.aws|\.gnupg)(?:/|$)|(?:^|/)(?:\.env(?:\.[^/]*)?|\.netrc|\.git-credentials|\.pypirc|"
    r"\.npmrc|local\.settings\.json|id_(?:rsa|dsa|ecdsa|ed25519)|"
    r"secrets?(?:(?:[._-][^/]*)?\.(?:env|ini|json|toml|txt|ya?ml))?|"
    r"[^/]*\.(?:pem|key|p12|pfx|kdbx))$"
)
PRIVATE_KEY = re.compile(
    rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----(?:\r?\n|\\r\\n|\\n)"
    rb"[A-Za-z0-9+/]{16,}"
)
SOPS = re.compile(rb"^sops:\n(?:[ \t].*\n)*?[ \t]+mac: ENC\[", re.MULTILINE)
PEM = re.compile(rb"^-----BEGIN ([A-Z0-9 ]+)-----$", re.MULTILINE)
LFS_POINTER = b"version https://git-lfs.github.com/spec/v1\n"

MATERIALIZE = """import hashlib
from pathlib import Path
import sys
import tarfile

stage = Path(__file__).resolve().parent
workspace = stage / "source"
workspace.mkdir()
with (stage / "source.tar").open("rb") as stream:
    if hashlib.file_digest(stream, "sha256").hexdigest() != sys.argv[1]:
        raise RuntimeError("staged source archive does not match the host digest")
    stream.seek(0)
    with tarfile.open(fileobj=stream) as archive:
        archive.extractall(workspace, filter="tar")
if __name__ == "__main__":
    print(workspace)
"""


def git(root, *args, isolated=False):
    env = {
        name: value for name, value in os.environ.items() if not name.startswith("GIT_")
    }
    env["GIT_NO_LAZY_FETCH"] = "1"
    if isolated:
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    return subprocess.run(
        [
            "git",
            "--no-optional-locks",
            "-c",
            "core.fsmonitor=false",
            "-C",
            str(root),
            *args,
        ],
        capture_output=True,
        check=True,
        env=env,
        timeout=30,
    ).stdout


def source_archive(root, destination):
    if (
        Path(os.fsdecode(git(root, "rev-parse", "--show-toplevel").rstrip(b"\n")))
        != root
    ):
        raise ValueError(f"expected the root of a Git working tree: {root}")
    commit = git(root, "rev-parse", "HEAD").decode().strip()
    tree = git(root, "rev-parse", f"{commit}^{{tree}}").decode().strip()
    index = git(root, "ls-files", "--stage", "-z").split(b"\0")
    tracked = set()
    for entry in filter(None, index):
        fields, name = entry.split(b"\t", 1)
        mode, _, stage = fields.split()
        if mode == b"160000" or stage != b"0":
            raise ValueError(
                f"submodule or unmerged path is unsupported: {os.fsdecode(name)}"
            )
        tracked.add(os.fsdecode(name))

    untracked = set(
        os.fsdecode(
            git(root, "ls-files", "--others", "--exclude-standard", "-z")
        ).split("\0")
    ) - {""}
    omitted, count = [], 0
    with tarfile.open(destination, "w") as archive:
        for name in sorted(tracked | untracked):
            relative = Path(name)
            if relative.is_absolute() or {".git", ".."} & set(relative.parts):
                raise ValueError(f"unsafe source path: {name}")
            path = root / relative
            if path.parent.resolve() != path.parent:
                raise ValueError(f"source path traverses a symlink: {name}")
            if not (path.exists() or path.is_symlink()):
                continue  # Preserve working tree deletions.
            member = archive.gettarinfo(path, arcname=name)
            if member is None:
                raise ValueError(f"unsupported source entry: {name}")
            if member.issym():
                if Path(
                    member.linkname
                ).is_absolute() or not path.resolve().is_relative_to(root):
                    raise ValueError(f"source symlink escapes the project: {name}")
                if SECRET_NAME.search(name) or SECRET_NAME.search(member.linkname):
                    raise ValueError(
                        f"source symlink points to a likely secret: {name}"
                    )
                data = None
            elif member.isreg() or member.islnk():
                data = path.read_bytes()
                if data.startswith(LFS_POINTER):
                    raise ValueError(f"unresolved Git LFS pointer: {name}")
                template = relative.name in {
                    ".env.example",
                    ".env.sample",
                    ".env.template",
                }
                if PRIVATE_KEY.search(data) or (
                    SECRET_NAME.search(name)
                    and not (template and name in tracked)
                    and not SOPS.search(data)
                    and set(PEM.findall(data)) != {b"CERTIFICATE"}
                ):
                    if name in tracked:
                        raise ValueError(f"tracked likely-secret path: {name}")
                    omitted.append(name)
                    continue
                # Store hardlinks independently so omitting a path cannot break the archive.
                member.type = tarfile.REGTYPE
                member.linkname = ""
                member.size = len(data)
            else:
                raise ValueError(f"unsupported source entry: {name}")
            member.uid = member.gid = 0
            member.uname = member.gname = ""
            member.mode &= 0o777
            archive.addfile(member, io.BytesIO(data) if data is not None else None)
            count += 1
    with destination.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {
        "commit": commit,
        "tree": tree,
        "archive_sha256": digest,
        "archive_entries": count,
        "omitted_likely_secrets": omitted,
    }


def stage_project(root, staging):
    source = source_archive(root, staging / "source.tar")
    git(staging, "init", "--quiet", "--template=", isolated=True)
    (staging / "ai_source.py").write_text(MATERIALIZE, encoding="utf-8")
    return source


def write_hako_project(staging, command, *, net=("none",)):
    (staging / "hako.toml").write_text(
        '[vm.check]\nproject = "copy"\n'
        f"net = {json.dumps(net)}\n"
        f"run = {json.dumps(shlex.join(command), ensure_ascii=False)}\n",
        encoding="utf-8",
    )


def hako_run(staging, timeout):
    with subprocess.Popen(
        ["hako", "do", "check"],
        cwd=staging,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        start_new_session=True,
    ) as process:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            # Give Hako a chance to remove its VM before forcing the CLI to exit.
            process.terminate()
            try:
                process.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
            raise
    return subprocess.CompletedProcess(process.args, process.returncode, stdout, stderr)


def hako_cleanup_error(completed):
    return next(
        (
            line
            for line in completed.stderr.splitlines()
            if line.startswith("hako: could not remove ")
        ),
        None,
    )


def prepare(report, run_id):
    if not RUN_ID.fullmatch(run_id):
        raise ValueError("run-id must be a safe identifier")
    if not report["javascript"]["detected"]:
        raise ValueError(
            "managed preparation is supported only for JavaScript projects"
        )
    with tempfile.TemporaryDirectory(prefix="ai-environment-") as directory:
        staging = Path(directory)
        source = stage_project(Path(report["project"]), staging)
        write_hako_project(
            staging, ("python3", "/work/ai_source.py", source["archive_sha256"])
        )
        completed = hako_run(staging, 120)
        if error := hako_cleanup_error(completed):
            raise RuntimeError(error)
        if completed.returncode or completed.stdout.strip() != "/work/source":
            raise RuntimeError(
                completed.stderr.strip() or "missing Hako preparation receipt"
            )
    return {
        "run_id": run_id,
        "runner": "hako",
        "guest_path": "/work/source",
        "source": source,
        "cleanup": "removed",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    discover_parser = commands.add_parser("discover")
    discover_parser.add_argument("repo", type=Path)
    discover_parser.add_argument("--scope", action="append", default=[])
    discover_parser.add_argument("--json", action="store_true")
    prepare_parser = commands.add_parser(
        "prepare", help="verify a source copy in a throwaway Hako VM"
    )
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
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"ai-environment: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
