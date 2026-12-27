#!/usr/bin/env python3
"""Find supported project checks, or run explicitly selected checks."""

import argparse
import json
import runpy
import shlex
import subprocess
import sys
import tempfile
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

hako = runpy.run_path(str(Path(__file__).with_name("ai-environment.py")))


@dataclass(frozen=True)
class Check:
    id: str
    runner: str
    evidence: tuple[tuple[str, str], ...]
    command: tuple[str, ...]
    artifacts: str | None = None
    timeout: int = 900


def nix_checks(system, *names):
    return (
        "nix",
        "build",
        "--no-link",
        "--print-out-paths",
        "--no-write-lock-file",
        *(f".#checks.{system}.{name}" for name in names),
    )


def guest_shell(script, *, packages=()):
    setup = """mkdir .ai-verify-tools
export npm_config_cache="$PWD/.ai-verify-tools/npm-cache"
node --version
"""
    if packages:
        # Keep package installs on the throwaway run disk.
        inputs = shlex.join(f"nixpkgs#{name}" for name in packages)
        setup += f"nix profile add {inputs}\n"
    return ("bash", "--norc", "-euc", setup + script)


# Playwright and Electron download binaries built for a conventional Linux
# distribution. Hako provides nix-ld, but its base image has no desktop stack.
BROWSER_RUNTIME = r"""runtime=$(nix build --impure --no-link --print-out-paths --expr '
  with import <nixpkgs> {};
  let
    libraries = lib.makeLibraryPath [
      alsa-lib at-spi2-atk cairo cups dbus expat glib gtk3 libgbm libdrm
      libx11 libxcb libxcomposite libxdamage libxext libxfixes libxkbcommon
      libxrandr libxrender libxtst nspr nss pango systemd
    ];
    fonts = makeFontsConf { fontDirectories = [ dejavu_fonts liberation_ttf ]; };
  in writeText "ai-verify-browser" (libraries + "\n" + toString fonts)
')
mapfile -t runtime_paths < "$runtime"
export NIX_LD_LIBRARY_PATH="${runtime_paths[0]}:$NIX_LD_LIBRARY_PATH"
export FONTCONFIG_FILE="${runtime_paths[1]}"
"""

VITE_SETUP = r"""version=$(sed -nE 's/^  vite-plus: ([0-9][^ ]*)$/\1/p' pnpm-workspace.yaml)
test -n "$version"
node_version=$(node -p 'require("./package.json").engines.node')
npm install --prefix .ai-verify-tools --no-audit --no-fund --no-package-lock --no-save "vite-plus@$version" "node@$node_version"
export PATH="$PWD/.ai-verify-tools/node_modules/.bin:$PATH"
vp install --frozen-lockfile
"""
WEBSITE_BROWSER = """export BUN_INSTALL_CACHE_DIR="$PWD/.ai-verify-tools/bun-cache"
export PLAYWRIGHT_BROWSERS_PATH="$PWD/.ai-verify-tools/browsers"
cd web
bun install --frozen-lockfile
bun run test:e2e:install --only-shell
CONTENT_SOURCE=mock CONTENT_STRICT=1 bun run build
E2E_SERVER=built E2E_WORKERS=1 bun run test:e2e --project=desktop tests/gruppenstunden-ferien.spec.ts
"""
BROXY_BROWSER = """test ! -e /tmp/broxy-data/quota.jsonl
export BROXY_SCREENSHOT_DIR="$PWD/.ai-verify-artifacts"
mkdir .ai-verify-tools/lib
export PLAYWRIGHT_PACKAGE="$PWD/.ai-verify-tools"
npm install --prefix "$PLAYWRIGHT_PACKAGE/lib" --no-audit --no-fund --no-package-lock --no-save playwright@1.66.1
export PLAYWRIGHT_BROWSERS_PATH="$HOME/.cache/ms-playwright"
node "$PLAYWRIGHT_PACKAGE/lib/node_modules/playwright/cli.js" install --only-shell chromium
node tests/web.mjs
"""

PROFILES = {
    "yomi": (
        ("justfile", "check-quick:"),
        (
            Check(
                "quick",
                "nix",
                (("justfile", "check-quick:"),),
                nix_checks(
                    "x86_64-linux",
                    "custom-options",
                    "persistence",
                    "agent-instructions",
                ),
            ),
            Check(
                "sandbox",
                "nix",
                (
                    ("checks/default.nix", "sandboxed-test ="),
                    ("tests/sandboxed-test.nix", "runNixOSTest"),
                ),
                nix_checks("x86_64-linux", "sandboxed-test"),
            ),
        ),
    ),
    "website-astro": (
        ("web/playwright.config.ts", "E2E_SERVER"),
        (
            Check(
                "check",
                "vm",
                (("package.json", '"install:all"'), ("package.json", '"check"')),
                guest_shell(
                    'export BUN_INSTALL_CACHE_DIR="$PWD/.ai-verify-tools/bun-cache"\nbun run install:all\nbun run check',
                    packages=("bun",),
                ),
            ),
            Check(
                "visual",
                "vm",
                (
                    (".github/workflows/browser-tests.yml", "CONTENT_SOURCE: mock"),
                    ("web/tests/gruppenstunden-ferien.spec.ts", "ferien-phone.png"),
                ),
                guest_shell(BROWSER_RUNTIME + WEBSITE_BROWSER, packages=("bun",)),
                "web/test-results",
            ),
        ),
    ),
    "t3code-custom": (
        ("pnpm-workspace.yaml", "vite-plus:"),
        (
            Check(
                "check",
                "vm",
                (
                    ("package.json", '"check"'),
                    (".github/actions/setup-ci-deps/action.yml", "vp install"),
                ),
                guest_shell(VITE_SETUP + "\nvp run check"),
                timeout=1800,
            ),
            Check(
                "browser",
                "vm",
                (
                    ("apps/web/package.json", "vp test run"),
                    (".github/workflows/ci.yml", "install --only-shell chromium"),
                ),
                guest_shell(
                    BROWSER_RUNTIME
                    + VITE_SETUP
                    + """
export PLAYWRIGHT_BROWSERS_PATH="$PWD/.ai-verify-tools/browsers"
node apps/web/node_modules/playwright/cli.js install --only-shell chromium
vp run --filter @t3tools/web test
""",
                ),
                timeout=1800,
            ),
            Check(
                "desktop-smoke",
                "vm",
                (
                    ("scripts/smoke-desktop-app.ts", "Release launch check"),
                    (
                        ".github/workflows/ci.yml",
                        "xvfb-run -a node scripts/smoke-desktop-app.ts",
                    ),
                ),
                guest_shell(
                    BROWSER_RUNTIME
                    + VITE_SETUP
                    + """
vp run --filter @t3tools/desktop ensure:electron
vp run build:desktop
electron=$(node -p "require('./apps/desktop/node_modules/electron')")
xvfb-run -a node scripts/smoke-desktop-app.ts --executable "$electron" --app apps/desktop --artifacts-dir .ai-verify-artifacts
""",
                    packages=("xvfb-run",),
                ),
                ".ai-verify-artifacts",
                timeout=2400,
            ),
        ),
    ),
    "broxy": (
        ("package.blood", "broxy"),
        (
            Check(
                "protocols",
                "nix",
                (("flake.nix", "broxy-protocols"),),
                nix_checks("x86_64-linux", "protocols"),
            ),
            Check(
                "runtime",
                "nix",
                (("flake.nix", "broxy-live"), ("nix/test.nix", "machine.succeed")),
                nix_checks("x86_64-linux", "live", "module"),
            ),
            Check(
                "visual",
                "vm",
                (
                    ("tests/web.mjs", "BROXY_SCREENSHOT_DIR"),
                    ("web/dev.mjs", "127.0.0.1"),
                ),
                guest_shell(BROWSER_RUNTIME + BROXY_BROWSER),
                ".ai-verify-artifacts",
            ),
        ),
    ),
    "ai-skills": (
        ("flake.nix", "Personal agent skills"),
        (
            Check(
                "policy",
                "host",
                (("flake.nix", "skill-authoring-policy-check"),),
                (
                    "python3",
                    "-B",
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    "nix/tests",
                    "-p",
                    "test_*.py",
                ),
            ),
            Check(
                "nix",
                "nix",
                (("flake.nix", "skill-authoring-policy"),),
                ("nix", "flake", "check", "--no-write-lock-file"),
            ),
        ),
    ),
    "t3code-nix": (
        ("flake.nix", "T3 Code with shared memory"),
        (
            Check(
                "tests",
                "host",
                ((".forgejo/workflows/check.yml", "unittest discover"),),
                (
                    "python3",
                    "-B",
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    "tests",
                    "-p",
                    "test_*.py",
                ),
            ),
            Check(
                "package",
                "nix",
                (
                    ("flake.nix", "{inherit package;}"),
                    ("checks/default.nix", "t3code-module-check"),
                ),
                nix_checks("x86_64-linux", "package", "module"),
            ),
            Check(
                "runtime",
                "nix",
                (
                    ("flake.nix", "default = package"),
                    ("pkgs/t3code-release.nix", 'name = "t3"'),
                ),
                (
                    "nix",
                    "run",
                    "--no-write-lock-file",
                    ".#default",
                    "--",
                    "--version",
                ),
                timeout=2400,
            ),
        ),
    ),
}


def discover(root):
    def matches(source):
        name, marker = source
        path = root / name
        return (
            path.resolve() == path
            and path.is_file()
            and marker in path.read_text(encoding="utf-8")
        )

    profiles = [
        (name, checks) for name, (source, checks) in PROFILES.items() if matches(source)
    ]
    if len(profiles) != 1:
        raise ValueError(
            f"{'ambiguous' if profiles else 'unsupported'} project: {root}"
        )
    name, checks = profiles[0]
    return name, {
        check.id: [source for source in check.evidence if not matches(source)]
        for check in checks
    }


GUEST_RUN = """import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile

from ai_source import workspace

run_id, timeout, artifacts, *command = sys.argv[2:]
receipt = {"run_id": run_id, "command": command, "timed_out": False}
report = {"receipt": receipt, "logs": {}, "artifacts": []}
with tempfile.TemporaryDirectory() as temporary:
    logs = Path(temporary)
    with (logs / "stdout").open("wb") as out, (logs / "stderr").open("wb") as err:
        with subprocess.Popen(command, cwd=workspace, stdout=out, stderr=err,
                              start_new_session=True) as process:
            try:
                process.wait(timeout=int(timeout))
            except subprocess.TimeoutExpired:
                receipt["timed_out"] = True
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
            receipt["exit_code"] = process.returncode
    for name in ("stdout", "stderr"):
        with (logs / name).open("rb") as stream:
            stream.seek(max(0, (logs / name).stat().st_size - 4000))
            report["logs"][name] = stream.read(4000).decode(errors="replace")

if artifacts:
    directory = workspace / artifacts
    try:
        if directory.resolve() != directory:
            raise ValueError(f"artifact directory traverses a symlink: {artifacts}")
        for path in sorted(directory.rglob("*")):
            if path.is_file() and not path.is_symlink() and path.resolve() == path:
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                report["artifacts"].append({"path": str(path.relative_to(workspace)), "sha256": digest})
    except (OSError, RuntimeError, ValueError) as error:
        report["evidence_error"] = str(error)

print(json.dumps(report), flush=True)
code = receipt["exit_code"]
sys.exit(124 if receipt["timed_out"] else code if code >= 0 else 128 - code)
"""


def captured(command, **kwargs):
    return subprocess.run(
        command, capture_output=True, text=True, check=False, **kwargs
    )


def message(completed):
    return (
        completed.stderr.strip()
        or completed.stdout.strip()
        or f"exit {completed.returncode}"
    )


def run_vm(root, check, keep):
    run_id = f"verify-{check.id}-{uuid.uuid4().hex[:12]}"
    result = {"status": "blocked", "phase": "prepare", "run_id": run_id}
    try:
        with tempfile.TemporaryDirectory(prefix=f"{run_id}-") as directory:
            staging = Path(directory)
            source = hako["stage_project"](root, staging)
            result["source"] = source
            (staging / "ai-check.py").write_text(GUEST_RUN, encoding="utf-8")
            command = (
                "python3",
                "/work/ai-check.py",
                source["archive_sha256"],
                run_id,
                str(check.timeout),
                check.artifacts or "",
                *check.command,
            )
            hako["write_hako_project"](staging, command, net=("internet",))
            result.update(phase="run", guest_path="/work/source", runner="hako")
            completed = hako["hako_run"](staging, check.timeout + 300)
            result["transport_exit"] = completed.returncode
            result["hako_stderr"] = completed.stderr[-4000:]
            if error := hako["hako_cleanup_error"](completed):
                result.update(cleanup="failed", cleanup_error=error)
            try:
                evidence = json.loads(completed.stdout)
                receipt = evidence["receipt"]
                code = receipt["exit_code"]
                timed_out = receipt["timed_out"]
                if (
                    receipt["run_id"] != run_id
                    or receipt["command"] != list(check.command)
                    or type(code) is not int
                    or type(timed_out) is not bool
                    or not isinstance(evidence["logs"], dict)
                    or not isinstance(evidence["artifacts"], list)
                ):
                    raise ValueError("invalid guest receipt")
            except (ValueError, KeyError, TypeError) as error:
                raise RuntimeError(
                    "missing or invalid Hako guest receipt"
                    + (f": {message(completed)}" if completed.returncode else "")
                ) from error
            expected = 124 if timed_out else code if code >= 0 else 128 - code
            if completed.returncode != expected:
                raise RuntimeError("Hako and guest exit statuses differ")
            result.setdefault("cleanup", "removed")
            result.update(
                receipt=receipt,
                logs=evidence["logs"],
                artifacts=evidence["artifacts"],
                status="timed-out" if timed_out else "failed" if code else "passed",
                phase="complete",
            )
            if error := evidence.get("evidence_error"):
                result.update(phase="evidence", error=error)
                if result["status"] == "passed":
                    result["status"] = "blocked"
        if keep:
            report = (
                Path(tempfile.mkdtemp(prefix=f"{run_id}-evidence-")) / "report.json"
            )
            report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
            result["evidence_path"] = str(report)
    except subprocess.TimeoutExpired as error:
        result["error"] = str(error)
        if result["phase"] == "run":
            result.update(status="timed-out", cleanup="unconfirmed")
    except subprocess.CalledProcessError as error:
        result["error"] = error.stderr.decode(errors="replace").strip() or str(error)
    except (OSError, RuntimeError, ValueError) as error:
        result["error"] = str(error)
        if result["status"] == "passed":
            result.update(phase="evidence", status="blocked")
    return result


def run_check(root, check, keep):
    if check.runner == "vm":
        return run_vm(root, check, keep)
    try:
        commit = captured(["git", "rev-parse", "HEAD"], cwd=root)
        if commit.returncode:
            raise RuntimeError(message(commit))
        status = captured(
            ["git", "--no-optional-locks", "status", "--porcelain"], cwd=root
        )
        if status.returncode:
            raise RuntimeError(message(status))
        completed = subprocess.run(
            check.command, cwd=root, stdout=sys.stderr, check=False
        )
    except (OSError, RuntimeError) as error:
        return {"status": "blocked", "error": str(error)}
    return {
        "status": "failed" if completed.returncode else "passed",
        "exit_code": completed.returncode,
        "source": {
            "commit": commit.stdout.strip(),
            "working_tree": status.stdout.splitlines(),
        },
    }


def screenshot_hashes(report, profile):
    if report["profile"] != profile:
        raise ValueError("baseline belongs to another project profile")
    images = {}
    for entry in report["checks"]:
        if entry["id"] != "visual":
            continue
        result = entry["result"]
        if result["status"] != "passed":
            raise ValueError("visual check did not pass")
        for artifact in result["artifacts"]:
            path = artifact["path"]
            if path.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                images[path] = artifact["sha256"]
    if not images:
        raise ValueError("no screenshots recorded")
    return images


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", nargs="?", type=Path, default=Path.cwd())
    parser.add_argument("--check", action="append", default=[], metavar="ID")
    parser.add_argument("--run", action="store_true", help="execute selected checks")
    parser.add_argument(
        "--keep-workspace",
        action="store_true",
        help="save a host copy of the guest log tails and artifact manifest",
    )
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--baseline",
        type=Path,
        help="flag screenshot changes against an earlier passing visual JSON report",
    )
    args = parser.parse_args(argv)
    if args.run and not args.check:
        parser.error("--run requires at least one --check")
    if args.keep_workspace and not args.run:
        parser.error("--keep-workspace requires --run")

    root = args.repo.expanduser().resolve()
    try:
        name, missing = discover(root)
    except (OSError, ValueError) as error:
        parser.exit(1, f"ai-verify: {error}\n")
    unknown = set(args.check) - missing.keys()
    if unknown:
        parser.error(f"unknown checks for {name}: {', '.join(sorted(unknown))}")

    if args.baseline:
        if not args.run or "visual" not in args.check:
            parser.error("--baseline requires --run --check visual")
        try:
            expected = screenshot_hashes(json.loads(args.baseline.read_text()), name)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
            parser.error(f"invalid baseline: {error}")
    report = {"project": str(root), "profile": name, "checks": []}
    failed = False
    for check in PROFILES[name][1]:
        if args.check and check.id not in args.check:
            continue
        entry = asdict(check)
        entry["missing_evidence"] = missing[check.id]
        report["checks"].append(entry)
        if args.run:
            if entry["missing_evidence"]:
                result = {
                    "status": "blocked",
                    "error": "check evidence is missing from this checkout",
                }
            else:
                result = run_check(root, check, args.keep_workspace)
            entry["result"] = result
            failed |= result["status"] != "passed" or result.get("cleanup") == "failed"

    if args.baseline and not failed:
        try:
            actual = screenshot_hashes(report, name)
            changes = sorted(
                path
                for path in expected.keys() | actual.keys()
                if expected.get(path) != actual.get(path)
            )
            report["screenshot_changes"] = changes
            failed = bool(changes)
            if changes and not args.json:
                print("Review changed screenshots:", *changes, sep="\n")
        except ValueError as error:
            parser.exit(1, f"ai-verify: {error}\n")
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"{name} ({root})")
        for entry in report["checks"]:
            print(f"{entry['id']} [{entry['runner']}]  {shlex.join(entry['command'])}")
            for path, _ in entry["missing_evidence"]:
                print(f"  Check definition missing in {path}")
            if args.run:
                print(json.dumps(entry["result"], indent=2))
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
