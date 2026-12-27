import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CLI = REPO / "scripts/ops/ai-context.py"


class AiContextTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "AGENTS.md").write_text("Root guidance.\n", encoding="utf-8")
        (self.root / "src/nested").mkdir(parents=True)
        (self.root / "src/AGENTS.md").write_text("Source guidance.\n", encoding="utf-8")
        (self.root / "src/nested/AGENTS.md").write_text(
            "Nested guidance.\n", encoding="utf-8"
        )
        (self.root / "src/nested/app.py").write_text("pass\n", encoding="utf-8")
        (self.root / "justfile").write_text(
            "check:\n    pytest -q\n\nserve:\n    python3 -m app\n", encoding="utf-8"
        )
        workflow = self.root / ".forgejo/workflows/check.yml"
        workflow.parent.mkdir(parents=True)
        workflow.write_text("steps:\n  - run: just check\n", encoding="utf-8")
        self.skills = self.root / "skills"
        self.skills.mkdir()
        self.write_skill(
            "python-tests",
            "Run targeted Python tests.\n",
            "# Python test details\n" + "test data " * 100,
        )
        self.write_skill(
            "frontend-design", "Create polished website layouts.\n", "UI skill body."
        )
        self.side_effect = self.root / "should-not-exist"

    def tearDown(self):
        self.temporary.cleanup()

    def write_skill(self, name, description, body):
        folder = self.skills / name
        folder.mkdir()
        (folder / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: >\n  {description.strip()}\n---\n{body}\n",
            encoding="utf-8",
        )

    def run_cli(self, *args, root=None):
        environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        return subprocess.run(
            [sys.executable, str(CLI), str(root or self.root), *args],
            check=False,
            capture_output=True,
            text=True,
            env=environment,
        )

    def test_scopes_and_metadata_select_relevant_skill_without_running_commands(self):
        result = self.run_cli(
            "--scope",
            "src/nested/app.py",
            "--task",
            "Fix Python tests",
            "--skill-root",
            str(self.skills),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(
            [Path(item["path"]).name for item in report["agents"]],
            ["AGENTS.md", "AGENTS.md", "AGENTS.md"],
        )
        self.assertEqual(
            {item["path"] for item in report["agents"]},
            {"AGENTS.md", "src/AGENTS.md", "src/nested/AGENTS.md"},
        )
        self.assertEqual([item["name"] for item in report["skills"]], ["python-tests"])
        self.assertTrue(
            any(item["command"] == "pytest -q" for item in report["commands"])
        )
        self.assertTrue(any(item["kind"] == "ci" for item in report["commands"]))
        self.assertFalse(self.side_effect.exists())

    def test_substrings_and_generic_verbs_do_not_select_skills(self):
        self.write_skill("how", "Explain system mechanics.", "Unrelated.")
        result = self.run_cli(
            "--task", "Show current status", "--skill-root", str(self.skills)
        )
        self.assertEqual(json.loads(result.stdout)["skills"], [])

    def test_reusable_skill_uses_managed_authoring_guide(self):
        for name in ("skill-authoring", "skill-creator"):
            self.write_skill(name, "Create reusable skills.", "Guide.")
        result = self.run_cli(
            "--task", "Create a reusable skill", "--skill-root", str(self.skills)
        )
        self.assertEqual(
            [s["name"] for s in json.loads(result.stdout)["skills"]],
            ["skill-authoring"],
        )

    def test_external_workflow_directory_is_not_read(self):
        with tempfile.TemporaryDirectory() as external:
            (Path(external) / "external.yml").write_text(
                "steps:\n  - run: just outside\n"
            )
            (self.root / ".github").mkdir()
            (self.root / ".github/workflows").symlink_to(external)
            result = self.run_cli("--scope", "src")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("just outside", result.stdout)

    def test_explicit_skill_override_wins_and_unknown_override_fails(self):
        result = self.run_cli(
            "--task",
            "unrelated",
            "--skill",
            "frontend-design",
            "--skill-root",
            str(self.skills),
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [item["name"] for item in json.loads(result.stdout)["skills"]],
            ["frontend-design"],
        )

        missing = self.run_cli("--skill", "absent", "--skill-root", str(self.skills))
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("unknown skill override", missing.stderr)

    def test_explicit_tool_override_wins_and_unknown_override_fails(self):
        result = self.run_cli("--tool", "pytest -q")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [item["command"] for item in json.loads(result.stdout)["tools"]],
            ["pytest -q"],
        )

        missing = self.run_cli("--tool", "just absent")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("unknown tool override", missing.stderr)

    def test_catalog_deduplicates_tools_and_reports_per_source_costs(self):
        (self.root / ".github/workflows").mkdir(parents=True)
        (self.root / ".github/workflows/other.yml").write_text(
            "steps:\n  - run: just check\n", encoding="utf-8"
        )
        report = json.loads(self.run_cli("--scope", "src").stdout)
        check = next(
            item for item in report["tools"] if item["command"] == "just check"
        )
        self.assertEqual(len(check["sources"]), 2)
        self.assertEqual(report["commands"], report["tools"])
        self.assertEqual(
            sum(item["source_bytes"] for item in report["source_costs"]),
            report["full_bytes"],
        )
        self.assertTrue(
            all("selected_bytes" in item for item in report["source_costs"])
        )

    def test_lifecycle_audit_cites_markers_and_conflicting_lines(self):
        (self.root / "AGENTS.md").write_text(
            "Always run deployment checks.\n", encoding="utf-8"
        )
        self.write_skill(
            "old-deploy",
            "Deployment checks.",
            "Deprecated: use deploy-checks instead.\nDo not run deployment checks.\n",
        )
        self.write_skill("deploy-checks", "Deployment checks.", "Current guide.")
        report = json.loads(
            self.run_cli(
                "--task", "deployment checks", "--skill-root", str(self.skills)
            ).stdout
        )
        lifecycle = report["lifecycle_audit"]
        obsolete = next(item for item in lifecycle if item["kind"] == "lifecycle")
        self.assertEqual(obsolete["source"]["name"], "old-deploy")
        self.assertEqual(obsolete["evidence"]["line"], 6)
        conflict = next(item for item in lifecycle if item["kind"] == "conflict")
        self.assertEqual(conflict["left"]["line"], 1)
        self.assertEqual(conflict["right"]["line"], 7)
        overlap = next(item for item in lifecycle if item["kind"] == "overlap")
        self.assertEqual(
            {overlap["left"]["name"], overlap["right"]["name"]},
            {"deploy-checks", "old-deploy"},
        )
        self.assertEqual(
            {item["name"] for item in report["skill_catalog"]},
            {"deploy-checks", "old-deploy"},
        )

    def test_output_is_bounded_and_reports_byte_coverage(self):
        result = self.run_cli(
            "--task",
            "Python tests",
            "--skill-root",
            str(self.skills),
            "--max-output-bytes",
            "1600",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLessEqual(len(result.stdout.encode("utf-8")), 1600)
        report = json.loads(result.stdout)
        self.assertGreater(report["full_bytes"], report["selected_bytes"])
        self.assertEqual(
            sum(item["source_bytes"] for item in report["source_costs"]),
            report["full_bytes"],
        )
        self.assertEqual(
            sum(item["selected_bytes"] for item in report["source_costs"]),
            report["selected_bytes"],
        )
        self.assertGreaterEqual(report["coverage_percent"], 0)
        self.assertLessEqual(report["coverage_percent"], 100)

    def test_linked_skill_and_package_scripts(self):
        catalog = self.root / "catalog"
        catalog.mkdir()
        (catalog / "linked").symlink_to(self.skills / "python-tests")
        (self.root / "package.json").write_text(
            json.dumps(
                {
                    "packageManager": "pnpm@10",
                    "scripts": {
                        "dev": "unused",
                        "test:unit": "unused",
                        "postinstall": "no",
                    },
                }
            )
        )
        (self.root / "README.md").symlink_to(self.root / "AGENTS.md")
        report = json.loads(
            self.run_cli("--skill-root", str(catalog), "--skill", "python-tests").stdout
        )
        self.assertEqual(report["available"]["skills"], 1)
        self.assertEqual(
            {
                row["command"]
                for row in report["commands"]
                if row["source"] == "package.json"
            },
            {"pnpm run dev", "pnpm run test:unit"},
        )

    def test_recipe_and_inferred_commands_are_distinct(self):
        (self.root / "flake.nix").write_text("{}")
        report = json.loads(self.run_cli().stdout)
        commands = {(r["kind"], r["command"]) for r in report["commands"]}
        self.assertIn(("recipe", "just check"), commands)
        self.assertIn(("inferred", "nix flake check --no-build"), commands)

    def test_scope_cannot_escape_project(self):
        result = self.run_cli("--scope", "../outside")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("scope leaves project", result.stderr)

    def test_scoped_agents_ignore_symlinks_outside_project(self):
        outside = self.root.parent / "outside-agents.md"
        outside.write_text("Secret outside guidance.\n", encoding="utf-8")
        try:
            (self.root / "AGENTS.md").unlink()
            (self.root / "AGENTS.md").symlink_to(outside)
            (self.root / "src/nested/AGENTS.md").unlink()
            (self.root / "src/nested/AGENTS.md").symlink_to(outside)
            result = self.run_cli("--scope", "src/nested/app.py")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("Secret outside guidance", result.stdout)
            self.assertNotIn(
                "AGENTS.md",
                {item["path"] for item in json.loads(result.stdout)["agents"]},
            )
        finally:
            outside.unlink(missing_ok=True)

    def test_real_yomi_discovers_repository_verification_commands(self):
        result = self.run_cli(
            "--task",
            "NixOS verification",
            "--scope",
            "scripts/ops/ai-context.py",
            "--max-output-bytes",
            "12000",
            root=REPO,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertIn("AGENTS.md", {item["path"] for item in report["agents"]})
        commands = {item["command"] for item in report["commands"]}
        self.assertTrue(
            any(command.startswith("just check-quick") for command in commands)
        )
        self.assertTrue(
            any(
                command == "just lint" or command.startswith("just lint")
                for command in commands
            )
        )
        self.assertTrue(
            any(
                item["kind"] == "ci" and item["command"] == "just check"
                for item in report["commands"]
            )
        )
        self.assertLessEqual(len(report["commands"]), 32)


if __name__ == "__main__":
    unittest.main()
