"""Show what each agent harness gets: instruction blocks, skills and models.

Reads the evaluated Home Manager configuration. On the machine it runs on it
also reads the instruction files themselves and reports blocks that are
missing, stale or written by something else.
"""

import argparse
import getpass
import json
import re
import socket
import subprocess
from datetime import datetime, timezone
from pathlib import Path

APPLY = """cfg: let
  ai = cfg.yomi.ai;
in {
  inherit (ai) models skillsCheckout instructionFiles legacyMarkers;
  home = cfg.home.homeDirectory;
  blocks = builtins.mapAttrs (_: b: {
    inherit (b) enable harnesses text;
    source = toString b.source;
  }) ai.instructions;
  skillPaths = builtins.filter (p: builtins.match ".*/skills/[^/]+" p != null)
    (builtins.attrNames cfg.home.file);
  targets = { copilot = ".copilot/skills"; } // builtins.mapAttrs (_: t: t.dir) (builtins.removeAttrs cfg.skills.targets
    (builtins.filter (n: !cfg.skills.targets.${n}.enable) (builtins.attrNames cfg.skills.targets)));
}"""

MARKER = re.compile(r"<!-- BEGIN (.+?) -->\n(.*?)\n<!-- END \1 -->", re.S)


def evaluate(host, user):
    attr = f".#nixosConfigurations.{host}.config.home-manager.users.{user}"
    out = subprocess.run(
        ["nix", "eval", "--json", attr, "--apply", APPLY],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return json.loads(out)


def relative(source):
    return source.split("-source/", 1)[-1]


def skill_problems(home, paths, checkout):
    for path in paths:
        entry = home / path / "SKILL.md"
        if not entry.is_file():
            yield f"{entry} missing or broken"
        elif (
            checkout
            and entry.resolve()
            != (Path(checkout) / "skills" / entry.parent.name / "SKILL.md").resolve()
        ):
            yield f"{entry} does not point to the configured checkout"


def policy_errors(text, skills):
    # In the skill routing block, backticks mark names to resolve.
    for name in sorted(set(re.findall(r"`([a-z0-9-]+)`", text)) - set(skills)):
        yield f"skill route missing: {name}"


def model_errors(models, manifest):
    providers = manifest["providers"]
    for key, provider in (("codex", "codex"), ("claude", "claudeAgent")):
        known = {item["slug"] for item in providers[provider]["models"]}
        for role, name in models[key].items():
            if not role.endswith("Effort") and name not in known:
                yield f"{key}.{role} {name} absent from cached T3 catalog"


def doctor(cfg):
    errors = []
    home = Path(cfg["home"])
    catalog = home / ".t3/userdata/model-manifest.json"
    try:
        data = json.loads(catalog.read_text())
        fetched = datetime.fromtimestamp(data["fetchedAtMs"] / 1000, timezone.utc)
        print(
            f"T3 catalog snapshot {fetched.date()} (availability still requires a live check)"
        )
        errors.extend(model_errors(cfg["models"], data["manifest"]))
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        errors.append("T3 model catalog unavailable or unreadable")
    for harness, file in cfg["instructionFiles"].items():
        path = home / file
        if not path.exists():
            continue
        text = path.read_text()
        names = [name for name, _ in MARKER.findall(text) if name.startswith("YOMI ")]
        if (
            len(set(names)) != len(names)
            or len(names) != text.count("<!-- BEGIN YOMI ")
            or len(names) != text.count("<!-- END YOMI ")
        ):
            errors.append(f"{harness}: duplicate or unmatched managed instructions")
        directory = cfg["targets"].get(harness)
        if directory:
            skills = [
                Path(p).name
                for p in cfg["skillPaths"]
                if str(Path(p).parent) == directory
            ]
            route = dict(MARKER.findall(text)).get("YOMI skill-usage", "")
            errors.extend(f"{harness}: {e}" for e in policy_errors(route, skills))
    return errors


def differences(base, other):
    for name in ("models", "instructionFiles", "targets", "skillsCheckout"):
        if base[name] != other[name]:
            yield name
    for name in sorted(base["blocks"].keys() | other["blocks"].keys()):

        def policy(config, name):
            block = config["blocks"].get(name)
            if block and block["enable"]:
                return sorted(block["harnesses"]), block["text"]
            return None

        if policy(base, name) != policy(other, name):
            yield f"instructions/{name}"
    for path in sorted(set(base["skillPaths"]) ^ set(other["skillPaths"])):
        yield ("missing " if path in base["skillPaths"] else "extra ") + path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host", nargs="?", default=socket.gethostname())
    parser.add_argument("--user", default=getpass.getuser())
    parser.add_argument("--doctor", action="store_true")
    parser.add_argument(
        "--compare",
        nargs="+",
        metavar="HOST",
        help="compare evaluated host configurations",
    )
    args = parser.parse_args()
    if args.compare and args.doctor:
        parser.error("doctor only checks installed files on this machine")
    cfg = evaluate(args.host, args.user)
    if args.compare:
        for host in args.compare:
            changes = list(differences(cfg, evaluate(host, args.user)))
            print(
                f"{host} vs {args.host}: "
                + (", ".join(changes) or "same configured capabilities")
            )
        return
    local = args.host == socket.gethostname()

    print(f"Models on {args.host} (yomi.ai.models):")
    for provider, roles in cfg["models"].items():
        print(f"  {provider}: " + ", ".join(f"{r}={m}" for r, m in roles.items()))
    checkout = cfg["skillsCheckout"]
    print(
        "Skills: live from " + checkout
        if checkout
        else "Skills: pinned flake input (just bump-skills)"
    )

    problems = 0
    if args.doctor:
        if not local:
            parser.error("doctor checks the local host only")
        for error in doctor(cfg):
            print(f"  ! {error}")
            problems += 1
    for harness, file in cfg["instructionFiles"].items():
        wanted = {
            name: b
            for name, b in cfg["blocks"].items()
            if b["enable"] and harness in b["harnesses"]
        }
        print(f"\n{harness}: ~/{file}")
        for name, b in wanted.items():
            print(f"  block {name:<12} {relative(b['source'])}")
        if harness in cfg["targets"]:
            directory = cfg["targets"][harness]
            paths = [p for p in cfg["skillPaths"] if str(Path(p).parent) == directory]
            print(f"  skills       {len(paths)} in ~/{directory}")
            if local:
                for problem in skill_problems(Path(cfg["home"]), paths, checkout):
                    problems += 1
                    print(f"  ! {problem}")
        if not local:
            continue
        path = Path(cfg["home"]) / file
        found = dict(MARKER.findall(path.read_text())) if path.exists() else {}
        for name, b in wanted.items():
            text = found.pop(f"YOMI {name}", None)
            if text is None:
                problems += 1
                print(f"  ! {name} is missing: run `just ai-sync`")
            elif text.strip() != b["text"].strip():
                problems += 1
                print(f"  ! {name} differs from the evaluated text: run `just ai-sync`")
        for marker in found:
            stale = marker.startswith("YOMI ") or marker in cfg["legacyMarkers"]
            problems += stale
            note = "stale, run `just ai-sync`" if stale else "written by another tool"
            print(f"  {'!' if stale else '-'} {marker}: {note}")
    if local:
        print(
            "\nAll blocks current and managed skill links verified."
            if not problems
            else f"\n{problems} problem(s)."
        )
    raise SystemExit(1 if problems else 0)


if __name__ == "__main__":
    main()
