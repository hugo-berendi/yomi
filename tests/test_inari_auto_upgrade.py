"""Regression tests for the generated Inari auto-upgrade scripts."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class InariAutoUpgradeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Evaluate the production module's script strings without fetching or
        # building the host closure. Only the arguments these scripts use matter.
        modules = """
          let
            lib = {
              mkBefore = value: value;
              mkIf = condition: value: if condition then value else {};
              escapeShellArg = value: value;
              getExe = value: value;
            };
            pkgs = {
              coreutils = "/fake/coreutils";
              gawk = "/fake/awk";
              jq = "/fake/jq";
              writeShellScript = name: script:
                if name == "inari-upgrade-preflight" then script else "/fake/" + name;
              writeShellScriptBin = name: _: "/fake/" + name;
            };
            config = {
              system.autoUpgrade.enable = true;
              systemd.package = "/fake/systemd";
              nix.settings.build-dir = "/nix/build";
              boot.loader.efi.efiSysMountPoint = "/boot";
            };
            upgrade = (import ./hosts/nixos/inari/auto-upgrade.nix {
              inherit lib pkgs config;
            }).config.systemd.services.nixos-upgrade;
          in {
            inherit (upgrade) script;
            inherit (upgrade.serviceConfig) ExecStartPre;
          }
        """
        result = subprocess.run(
            ["nix-instantiate", "--eval", "--strict", "--json", "--expr", modules],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        cls.scripts = json.loads(result.stdout)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def executable(self, name, content):
        path = self.directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/usr/bin/env bash\n" + content + "\n")
        path.chmod(0o755)
        return path

    def bash(self, script, **environment):
        return subprocess.run(
            ["bash", "-ec", script.replace("/fake/", f"{self.directory}/")],
            check=False,
            capture_output=True,
            text=True,
            env=os.environ | environment,
        )

    def rebuild(self, rebuild_status, health_status, changed=True):
        self.executable(
            "coreutils/bin/readlink",
            'if [[ -f "$GENERATION" ]]; then echo /new; else echo /old; fi',
        )
        self.executable("coreutils/bin/timeout", 'shift 2; exec "$@"')
        self.executable("inari-deployment-health", "exit 90")
        live = self.executable(
            "live-health", 'echo "checked live generation"; exit "$HEALTH_STATUS"'
        )
        before_rebuild = self.scripts["script"].replace(
            "/run/current-system/sw/bin/yomi-deployment-health", str(live)
        )
        generation = self.directory / "generation"
        generation.unlink(missing_ok=True)
        return self.bash(
            before_rebuild
            + ('touch "$GENERATION"\n' if changed else "")
            + """bash -c 'exit "$REBUILD_STATUS"'""",
            GENERATION=str(generation),
            REBUILD_STATUS=str(rebuild_status),
            HEALTH_STATUS=str(health_status),
        )

    def test_partial_switch_checks_live_generation_and_preserves_original_failure(self):
        for health_status in (0, 1, 124):
            with self.subTest(health_status=health_status):
                result = self.rebuild(4, health_status)
                self.assertEqual(result.returncode, 4)
                self.assertIn("checked live generation", result.stdout)
                self.assertIn("changed to /new", result.stderr)
                if health_status:
                    self.assertIn(f"health check exited {health_status}", result.stderr)

    def test_successful_rebuild_uses_health_result(self):
        for health_status in (0, 1):
            with self.subTest(health_status=health_status):
                result = self.rebuild(0, health_status)
                self.assertEqual(result.returncode, health_status)
                self.assertIn("checked live generation", result.stdout)

    def test_unchanged_generation_is_checked_after_failed_rebuild(self):
        result = self.rebuild(1, 0, changed=False)
        self.assertEqual(result.returncode, 1)
        self.assertIn("checked live generation", result.stdout)
        self.assertIn("checking the running system", result.stderr)
        self.assertNotIn("generation changed", result.stderr)

    def preflight(self, *, low_space="", memory_kib=12 * 1024 * 1024, backup_at=199999):
        hold, script = self.scripts["ExecStartPre"]
        self.assertEqual(hold, "/fake/yomi-release/bin/yomi-release check-hold")
        self.executable(
            "coreutils/bin/df",
            'echo Avail; if [[ "$4" == "$LOW_SPACE" ]]; then echo 64; else echo 20480; fi',
        )
        self.executable("coreutils/bin/date", "echo 200000")
        self.executable("awk", 'exec awk "$@"')
        self.executable("jq", "cat >/dev/null; echo 0")
        self.executable("systemd/bin/loginctl", "echo '[]'")
        memory = self.directory / "meminfo"
        memory.write_text(f"MemAvailable: {memory_kib} kB\n")
        backup = self.directory / "state.prom"
        backup.write_text(
            f'yomi_restic_last_success_timestamp_seconds{{backup="state"}} {backup_at}\n'
        )
        return self.bash(
            script.replace("/proc/meminfo", str(memory)).replace(
                "/var/lib/restic-metrics/state.prom", str(backup)
            ),
            LOW_SPACE=low_space,
        )

    def test_preflight_accepts_sufficient_resources_and_fresh_backup(self):
        result = self.preflight()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_preflight_reports_each_low_space_location(self):
        for path in ("/nix/store", "/var", "/nix/build", "/boot"):
            with self.subTest(path=path):
                result = self.preflight(low_space=path)
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"{path} has 64 MiB free", result.stderr)

    def test_preflight_reports_insufficient_memory_and_stale_backup(self):
        result = self.preflight(memory_kib=1024 * 1024, backup_at=20000)
        self.assertEqual(result.returncode, 1)
        self.assertIn("1024 MiB RAM available", result.stderr)
        self.assertIn("no confirmed state backup", result.stderr)


if __name__ == "__main__":
    unittest.main()
