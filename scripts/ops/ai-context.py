"""Discover project instructions and verification commands without running them."""

import argparse
import json
import os
import re
from pathlib import Path

COMMAND_FILES = {
    "justfile",
    "Justfile",
    "Makefile",
    "GNUmakefile",
    "package.json",
    "pyproject.toml",
    "tox.ini",
    "Cargo.toml",
    "go.mod",
    "flake.nix",
    "composer.json",
    "build.gradle",
    "build.gradle.kts",
    "Taskfile.yml",
    "Taskfile.yaml",
    ".gitlab-ci.yml",
    "Jenkinsfile",
    "azure-pipelines.yml",
}
WORKFLOW_DIRS = (".github/workflows", ".forgejo/workflows", ".circleci")
COMMAND_WORDS = re.compile(
    r"^(?:just|make|nix|pytest|python(?:3)?|uv|tox|ruff|mypy|cargo|go|npm|npx|"
    r"pnpm|yarn|bun|deno|dotnet|gradle|mvn|composer|phpunit|docker|podman|"
    r"shellcheck|pre-commit|task|cmake|ctest|bash|sh)\b"
)
TOKEN = re.compile(r"[a-z0-9][a-z0-9+._/-]*")
LIFECYCLE = re.compile(r"^(?:deprecated|obsolete|superseded|retired|archived)\b", re.I)
DIRECTIVE = re.compile(r"^(?:(always|must|do not|must not|never)\s+)(.+?)[.!]?$", re.I)
STOP_WORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "for",
    "from",
    "in",
    "is",
    "it",
    "of",
    "on",
    "or",
    "the",
    "to",
    "with",
    "use",
    "using",
    "into",
    "this",
    "that",
    "when",
    "what",
    "how",
    "work",
    "project",
}
MAX_SOURCE_FILE_BYTES = 512 * 1024
IGNORED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "vendor",
    "target",
    "dist",
    "build",
}


def read_text(path):
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_SOURCE_FILE_BYTES)
    except OSError:
        return ""
    return data[:MAX_SOURCE_FILE_BYTES].decode("utf-8", errors="replace")


def project_root(path):
    root = path.expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"project path is not a directory: {root}")
    return root


def agent_files(root):
    candidate = root / "AGENTS.md"
    return [candidate] if candidate.is_file() and not candidate.is_symlink() else []


def walk_files(root):
    for current, directories, filenames in os.walk(root, followlinks=False):
        directories[:] = sorted(
            name
            for name in directories
            if name not in IGNORED_DIRS
            and not (
                Path(current) == root
                and name == ".claude"
                and (root / name / "worktrees").exists()
            )
        )
        for filename in filenames:
            path = Path(current) / filename
            if path.is_file() and not path.is_symlink():
                yield path


def scoped_agents(root, agents, scopes):
    if not scopes:
        return agents
    selected = set(agents)
    for raw_scope in scopes:
        target = resolve_scope(root, raw_scope)
        directory = target if target.is_dir() else target.parent
        for parent in (directory, *directory.parents):
            candidate = parent / "AGENTS.md"
            if (
                candidate.is_relative_to(root)
                and candidate.is_file()
                and not candidate.is_symlink()
                and candidate.resolve().is_relative_to(root)
            ):
                selected.add(candidate)
        if target.is_dir():
            selected.update(
                path for path in walk_files(target) if path.name == "AGENTS.md"
            )
    return sorted(selected)


def resolve_scope(root, raw_scope):
    scope = Path(raw_scope)
    target = (root / scope).resolve() if not scope.is_absolute() else scope.resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"scope leaves project: {raw_scope}")
    if not target.exists():
        raise ValueError(f"scope does not exist: {raw_scope}")
    return target


def is_command_file(path, root):
    relative = path.relative_to(root)
    return (
        path.name in COMMAND_FILES
        or path.name in {"README.md", "CONTRIBUTING.md"}
        or path.suffix in {".yml", ".yaml"}
        and any(
            str(relative).startswith(directory + "/") for directory in WORKFLOW_DIRS
        )
    )


def command_files(root, agents, scopes):
    found = set(agents)
    for path in root.iterdir():
        if path.is_file() and not path.is_symlink() and is_command_file(path, root):
            found.add(path)
    for directory in WORKFLOW_DIRS:
        workflow_root = root / directory
        if workflow_root.is_dir() and workflow_root.resolve() == workflow_root:
            found.update(
                path
                for path in walk_files(workflow_root)
                if path.suffix in {".yml", ".yaml"}
            )
    for raw_scope in scopes:
        target = resolve_scope(root, raw_scope)
        directory = target if target.is_dir() else target.parent
        for parent in (directory, *directory.parents):
            if parent == root:
                break
            found.update(
                path
                for path in parent.iterdir()
                if path.is_file()
                and not path.is_symlink()
                and path.resolve().is_relative_to(root)
                and is_command_file(path, root)
            )
        if target.is_dir():
            found.update(
                path for path in walk_files(target) if is_command_file(path, root)
            )
    return sorted(found)


def command_entries(root, paths):
    entries = []
    seen = set()
    for path in paths:
        text = read_text(path)
        default = {
            "flake.nix": "nix flake check --no-build",
            "go.mod": "go test ./...",
            "Cargo.toml": "cargo test",
        }.get(path.name)
        if default:
            entries.append(
                {
                    "source": str(path.relative_to(root)),
                    "kind": "inferred",
                    "command": default,
                    "line": 1,
                }
            )
            continue
        if path.name == "package.json":
            try:
                package = json.loads(text)
            except ValueError:
                continue
            scripts = package.get("scripts") if isinstance(package, dict) else None
            if not isinstance(scripts, dict):
                continue
            manager = str(package.get("packageManager", "")).split("@")[0]
            if manager not in {"npm", "bun", "yarn", "pnpm"}:
                manager = next(
                    (
                        name
                        for name, lock in [
                            ("pnpm", "pnpm-lock.yaml"),
                            ("bun", "bun.lock"),
                            ("yarn", "yarn.lock"),
                        ]
                        if (root / lock).is_file()
                    ),
                    "npm",
                )
            for script in scripts:
                if re.fullmatch(
                    r"(?:dev|start|serve|build|preview|test|lint|check|typecheck|type-check|verify|repro)(?:[:.-][a-zA-Z0-9._:-]+)?",
                    script,
                ):
                    entries.append(
                        {
                            "source": str(path.relative_to(root)),
                            "kind": "project",
                            "command": f"{manager} run {script}",
                            "line": text[: text.find(json.dumps(script))].count("\n")
                            + 1,
                        }
                    )
            continue
        in_fence = False
        run_indent = None
        for number, line in enumerate(text.splitlines(), 1):
            stripped = line.strip()
            if path.name in {"justfile", "Justfile", "Makefile", "GNUmakefile"}:
                recipe = re.match(
                    r"^(build|run|dev|start|check|lint|test|verify|serve|preview|repro)(?:-[a-z0-9-]+)?(?=:)(?!=)",
                    line,
                )
                if recipe:
                    runner = "just" if path.name.lower() == "justfile" else "make"
                    entries.append(
                        {
                            "source": str(path.relative_to(root)),
                            "kind": "recipe",
                            "command": f"{runner} {recipe[0]}",
                            "line": number,
                        }
                    )
            if stripped.startswith(("```", "~~~")):
                in_fence = not in_fence
                continue
            command = stripped
            run_match = re.search(r"(?:^|\s)run:\s*(.*?)\s*$", command)
            extracted_run = run_match is not None
            if run_match:
                value = run_match.group(1).strip().strip("|>").strip()
                if value:
                    command = value
                else:
                    run_indent = len(line) - len(line.lstrip())
                    continue
            elif run_indent is not None:
                indent = len(line) - len(line.lstrip())
                if not stripped:
                    continue
                if indent <= run_indent:
                    run_indent = None
                else:
                    command = stripped
                    extracted_run = True
            if command.startswith("$"):
                command = command[1:].strip()
            elif (
                not in_fence
                and not extracted_run
                and path.name not in {"justfile", "Justfile", "Makefile", "GNUmakefile"}
            ):
                continue
            if not command or command.startswith(("#", "- ", "* ")):
                continue
            if not COMMAND_WORDS.match(command):
                continue
            kind = (
                "ci"
                if any(
                    str(path.relative_to(root)).startswith(directory + "/")
                    for directory in WORKFLOW_DIRS
                )
                or path.name in {".gitlab-ci.yml", "azure-pipelines.yml", "Jenkinsfile"}
                else "project"
            )
            key = (str(path), command)
            if key in seen:
                continue
            seen.add(key)
            entries.append(
                {
                    "source": str(path.relative_to(root)),
                    "line": number,
                    "kind": kind,
                    "command": command[:1000],
                }
            )
    return entries


def skill_roots(explicit):
    roots = [Path(item).expanduser() for item in explicit]
    if explicit:
        return roots
    codex_home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).expanduser()
    if os.environ.get("CLAUDECODE"):
        return [Path.home() / ".claude/skills"]
    roots.extend((codex_home / "skills", Path.home() / ".agents/skills"))
    return roots


def parse_skill(path):
    text = read_text(path)
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    end = next(
        (index for index in range(1, len(lines)) if lines[index].strip() == "---"), None
    )
    if end is None:
        return None
    metadata = {}
    index = 1
    while index < end:
        match = re.match(r"^(name|description):\s*(.*?)\s*$", lines[index])
        if not match:
            index += 1
            continue
        key, value = match.groups()
        value = value.strip(" '\"")
        if key == "description" and value in {">", "|", ">-", "|-", ">+", "|+"}:
            pieces = []
            index += 1
            while index < end and (
                not lines[index].strip() or lines[index][:1].isspace()
            ):
                if lines[index].strip():
                    pieces.append(lines[index].strip())
                index += 1
            metadata[key] = " ".join(pieces)
            continue
        metadata[key] = value
        index += 1
    if not metadata.get("name") or not metadata.get("description"):
        return None
    return {
        "path": path,
        "name": metadata["name"],
        "description": metadata["description"],
        "content": text,
    }


def discover_skills(roots):
    skills = {}
    for root in roots:
        if not root.is_dir():
            continue
        for path in sorted(
            [*root.glob("*/SKILL.md"), *root.glob(".system/*/SKILL.md")]
        ):
            skill = parse_skill(path)
            if skill:
                skills.setdefault(skill["name"], skill)
    return sorted(skills.values(), key=lambda item: item["name"])


def select_skills(skills, task, overrides):
    by_name = {skill["name"]: skill for skill in skills}
    missing = sorted(set(overrides) - set(by_name))
    if missing:
        raise ValueError("unknown skill override: " + ", ".join(missing))
    if overrides:
        return [by_name[name] for name in dict.fromkeys(overrides)]
    generic_terms = {
        "agent",
        "create",
        "fix",
        "git",
        "show",
        "write",
        "build",
        "check",
        "checks",
        "code",
        "develop",
        "development",
        "guide",
        "help",
        "lint",
        "project",
        "review",
        "reviews",
        "skill",
        "skills",
        "task",
        "test",
        "tests",
        "testing",
        "verification",
        "verify",
        "work",
    }
    task_tokens = tuple(token.strip(".") for token in TOKEN.findall(task.lower()))
    tokens = set(task_tokens)
    words = {word for word in tokens - STOP_WORDS if len(word) > 2}
    task_phrase = f" {' '.join(task_tokens)} "
    authoring = tokens & {"skill", "skills", "skill.md"} and tokens & {
        "write",
        "create",
        "author",
        "evaluate",
        "update",
        "revise",
        "reusable",
    }
    ranked = []
    for skill in skills:
        name = skill["name"].lower()
        name_terms = set(name.split("-")) - generic_terms
        description_tokens = tuple(
            token.strip(".") for token in TOKEN.findall(skill["description"].lower())
        )
        description_terms = set(description_tokens)
        matches = words & (description_terms - generic_terms)
        exact_name = name in tokens
        if name == "skill-creator" and "skill-authoring" in by_name and not exact_name:
            continue
        score = 2 * len(matches) + 3 * len(words & name_terms)
        if (
            matches
            and len(description_tokens) > 1
            and f" {' '.join(description_tokens)} " in task_phrase
        ):
            score += 3
        if name == "skill-authoring" and authoring:
            score += 8
        if name == "linux-test-environment" and (
            "hako" in tokens
            or ("vm" in tokens and tokens & {"guest", "test", "managed"})
        ):
            score += 6
        if exact_name or name_terms and name_terms <= words:
            score += 6
        if score < 3:
            continue
        ranked.append((score, skill["name"], skill))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    return [skill for _, _, skill in ranked]


def select_commands(commands, task, overrides, limit=32):
    words = {
        word
        for word in TOKEN.findall(task.lower())
        if word not in STOP_WORDS and len(word) > 2
    }
    verification_task = bool(
        words
        & {
            "check",
            "checks",
            "test",
            "tests",
            "verify",
            "verification",
            "build",
            "lint",
            "ci",
        }
    )
    startup_task = bool(
        words & {"start", "startup", "run", "launch", "serve", "develop", "development"}
    )

    def rank(entry):
        command = entry["command"].lower()
        searchable = " ".join([command, entry["kind"], *entry["sources"]]).lower()
        score = len(words & set(TOKEN.findall(searchable)))
        if entry["kind"] == "ci":
            score += 2
        if verification_task and re.search(
            r"\b(check|test|lint|build|verify|dry-build|eval|format)\b", command
        ):
            score += 3
        if startup_task and re.search(r"\b(start|serve|run|dev|launch)\b", command):
            score += 3
        return (-score, entry["kind"] != "ci", entry["source"], entry["line"])

    deduplicated = {}
    kind_priority = {"ci": 0, "recipe": 1, "project": 2, "inferred": 3}
    for entry in commands:
        normalized = entry["command"].strip()
        directory = Path(entry["source"]).parent
        # Workflow paths are evidence, not command working directories.
        key = (normalized, None if entry["kind"] == "ci" else directory)
        previous = deduplicated.get(key)
        if previous is None:
            deduplicated[key] = {
                **entry,
                "command": normalized,
                "sources": [entry["source"]],
            }
            continue
        if entry["source"] not in previous["sources"]:
            previous["sources"].append(entry["source"])
        if kind_priority.get(entry["kind"], 99) < kind_priority.get(
            previous["kind"], 99
        ):
            previous.update({**entry, "command": normalized})
    unique = list(deduplicated.values())
    if overrides:
        requested = dict.fromkeys(command.strip() for command in overrides)
        missing = requested.keys() - {entry["command"] for entry in unique}
        if missing:
            raise ValueError("unknown tool override: " + ", ".join(sorted(missing)))
        return [
            entry
            for command in requested
            for entry in unique
            if entry["command"] == command
        ]
    return sorted(unique, key=rank)[:limit]


def audit_lifecycle(agents, skills):
    findings = []
    directives = {}
    descriptions = {}
    for item in [*agents, *skills]:
        source = {key: str(item[key]) for key in ("path", "name") if key in item}
        if "description" in item:
            selector = tuple(TOKEN.findall(item["description"].casefold()))
            if selector in descriptions:
                findings.append(
                    {
                        "kind": "overlap",
                        "left": descriptions[selector],
                        "right": source,
                        "description": item["description"],
                    }
                )
            else:
                descriptions[selector] = source

        in_fence = False
        for number, line in enumerate(item["content"].splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith(("```", "~~~")):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            statement = stripped.lstrip("#*- ").replace("**", "")
            evidence = {"line": number, "text": stripped[:240]}
            if LIFECYCLE.match(statement):
                findings.append(
                    {"kind": "lifecycle", "source": source, "evidence": evidence}
                )
            match = DIRECTIVE.fullmatch(statement)
            if not match:
                continue
            mode, action = match.groups()
            positive = mode.casefold() in {"always", "must"}
            normalized = " ".join(action.casefold().split())
            citation = {**source, **evidence}
            opposite = directives.get((normalized, not positive))
            if opposite:
                left, right = (citation, opposite) if positive else (opposite, citation)
                findings.append({"kind": "conflict", "left": left, "right": right})
            directives.setdefault((normalized, positive), citation)
    return findings


def byte_length(value):
    return len(value.encode("utf-8"))


def trim_utf8(text, length):
    return text.encode("utf-8")[:length].decode("utf-8", errors="ignore")


def fit_output(report, max_bytes):
    source_costs = report["source_costs"]
    hidden_paths = set()

    def update_coverage():
        selected = {}
        for item in [*report["skills"], *report["agents"]]:
            selected[item["path"]] = byte_length(item["content"])
        for tool in report["tools"]:
            path = tool["source"]
            selected[path] = selected.get(path, 0) + byte_length(tool["command"])
        for item in source_costs:
            path = item["path"]
            item["selected_bytes"] = min(item["source_bytes"], selected.get(path, 0))
        report["selected_bytes"] = sum(item["selected_bytes"] for item in source_costs)
        report["coverage_percent"] = (
            round(100 * report["selected_bytes"] / report["full_bytes"], 1)
            if report["full_bytes"]
            else 100.0
        )
        report["source_costs"] = [
            item for item in source_costs if item["path"] not in hidden_paths
        ]
        if hidden_paths:
            hidden = [item for item in source_costs if item["path"] in hidden_paths]
            report["source_costs"].append(
                {
                    "path": None,
                    "sources": len(hidden),
                    "source_bytes": sum(item["source_bytes"] for item in hidden),
                    "selected_bytes": sum(item["selected_bytes"] for item in hidden),
                }
            )

    update_coverage()
    pretty = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if byte_length(pretty) <= max_bytes:
        return pretty
    while True:
        encoded = json.dumps(report, ensure_ascii=False, separators=(",", ":")) + "\n"
        over = byte_length(encoded) - max_bytes
        if over <= 0:
            return encoded
        report["output_truncated"] = True
        unselected = {
            item["path"] for item in source_costs if item["selected_bytes"] == 0
        } - hidden_paths
        if unselected:
            hidden_paths.update(unselected)
            update_coverage()
            continue
        if report["skill_catalog"]:
            report["skill_catalog"].pop()
            continue
        if report["lifecycle_audit"]:
            report["lifecycle_audit"].pop()
            continue
        content_item = next(
            (
                item
                for key in ("skills", "agents")
                for item in reversed(report[key])
                if item["content"]
            ),
            None,
        )
        if content_item:
            content_item["content"] = trim_utf8(
                content_item["content"],
                max(0, byte_length(content_item["content"]) - over - 16),
            )
            content_item["truncated"] = True
        elif report["tools"]:
            report["tools"].pop()
        elif report["skills"]:
            report["skills"].pop()
        elif report["agents"]:
            report["agents"].pop()
        else:
            raise ValueError(
                f"output limit too small; minimum is {byte_length(encoded)} bytes"
            )
        update_coverage()


def build_report(
    root, task, scopes, skill_overrides, tool_overrides, roots, skill_limit
):
    root_agents = agent_files(root)
    selected_agents = scoped_agents(root, root_agents, scopes)
    candidates = command_files(root, selected_agents, scopes)
    all_commands = command_entries(root, candidates)
    tools = select_commands(all_commands, task, tool_overrides)
    skills = discover_skills(roots)
    matching_skills = select_skills(skills, task, skill_overrides)
    selected_skills = (
        matching_skills if skill_overrides else matching_skills[:skill_limit]
    )
    agents_output = [
        {"path": str(path.relative_to(root)), "content": read_text(path)}
        for path in selected_agents
    ]
    skill_catalog = [
        {
            "name": skill["name"],
            "path": str(skill["path"]),
            "description": skill["description"],
        }
        for skill in matching_skills
    ]
    skills_output = [
        {**entry, "content": skill["content"]}
        for entry, skill in zip(skill_catalog, selected_skills, strict=False)
    ]
    source_paths = {str(path.relative_to(root)): path for path in candidates}
    source_paths.update((str(skill["path"]), skill["path"]) for skill in skills)
    source_costs = [
        {"path": label, "source_bytes": path.stat().st_size}
        for label, path in sorted(source_paths.items())
    ]
    return {
        "project": str(root),
        "task": task,
        "agents": agents_output,
        "commands": tools,
        "tools": tools,
        "skills": skills_output,
        "skill_catalog": skill_catalog,
        "lifecycle_audit": audit_lifecycle(agents_output, matching_skills),
        "source_costs": source_costs,
        "available": {
            "agents": len(selected_agents),
            "commands": len(all_commands),
            "skills": len(skills),
        },
        "full_bytes": sum(item["source_bytes"] for item in source_costs),
        "selected_bytes": 0,
        "coverage_percent": 0,
        "output_truncated": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", nargs="?", type=Path, default=Path.cwd())
    parser.add_argument(
        "--task", default="", help="task text used to select skills and rank tools"
    )
    parser.add_argument(
        "--scope",
        action="append",
        default=[],
        help="project-relative file or directory; repeatable",
    )
    parser.add_argument(
        "--skill",
        action="append",
        default=[],
        help="explicit skill-name override; repeatable",
    )
    parser.add_argument(
        "--tool", action="append", default=[], help="exact command override; repeatable"
    )
    parser.add_argument(
        "--skill-root", action="append", default=[], help="local skill root; repeatable"
    )
    parser.add_argument("--skill-limit", type=int, default=3)
    parser.add_argument("--max-output-bytes", type=int, default=16000)
    args = parser.parse_args(argv)
    if args.skill_limit < 0:
        parser.error("--skill-limit must not be negative")
    if args.max_output_bytes < 512:
        parser.error("--max-output-bytes must be at least 512")
    try:
        root = project_root(args.project)
        report = build_report(
            root,
            args.task,
            args.scope,
            args.skill,
            args.tool,
            skill_roots(args.skill_root),
            args.skill_limit,
        )
        print(fit_output(report, args.max_output_bytes), end="")
    except (OSError, ValueError) as error:
        parser.exit(1, f"ai-context: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
