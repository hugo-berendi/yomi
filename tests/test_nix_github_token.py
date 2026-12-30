import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "synthetic-token-for-regression-test"
STALE_CONFIG = (
    f"access-tokens = github.com={TOKEN}\n"
    "max-jobs = 2\n"
    f"\textra-access-tokens = github.com={TOKEN}"
)


class NixGitHubTokenTests(unittest.TestCase):
    def test_shells_and_nix_use_protected_include(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            template = root / "nix-github.conf"
            env = {
                "PATH": os.environ["PATH"],
                "HOME": directory,
                "NIX_CONF_DIR": directory,
                "XDG_CONFIG_HOME": directory,
                "XDG_CONFIG_DIRS": directory,
            }
            expression = """
              let
                module = import ./home/features/cli/git.nix {
                  lib.mkIf = condition: value: if condition then value else null;
                  pkgs = {};
                  osConfig.yomi.fleetSecrets.enable = true;
                  config.sops.placeholder.GITHUB_TOKEN = "PLACEHOLDER";
                  config.sops.templates."nix-github.conf".path = TEMPLATE_PATH;
                };
              in {
                template = module.sops.templates."nix-github.conf";
                include = module.xdg.configFile."nix/nix.conf".text;
                bash = module.programs.bash.initExtra;
                fish = module.programs.fish.interactiveShellInit;
              }
            """.replace("TEMPLATE_PATH", json.dumps(str(template)))
            result = subprocess.run(
                [
                    "nix",
                    "--extra-experimental-features",
                    "nix-command",
                    "eval",
                    "--json",
                    "--file",
                    "-",
                ],
                cwd=ROOT,
                input=expression,
                env=env,
                capture_output=True,
                text=True,
                check=True,
            )
            config = json.loads(result.stdout)
            self.assertEqual(config["template"]["mode"], "0600")
            self.assertNotIn("PLACEHOLDER", config["include"])
            template.touch(mode=0o600)
            template.write_text(
                config["template"]["content"].replace("PLACEHOLDER", TOKEN)
            )
            (root / "nix").mkdir()
            (root / "nix/nix.conf").write_text(config["include"])

            for shell in ("bash", "fish"):
                with self.subTest(shell=shell):
                    init = root / f"init.{shell}"
                    init.write_text(config[shell] + "\nexec env -0\n")
                    result = subprocess.run(
                        [shell, init],
                        env={**env, "GH_TOKEN": TOKEN, "NIX_CONFIG": STALE_CONFIG},
                        capture_output=True,
                        text=True,
                        check=True,
                    )
                    self.assertNotIn(TOKEN, result.stdout)
                    self.assertNotIn("GH_TOKEN=", result.stdout)
                    self.assertIn("NIX_CONFIG=max-jobs = 2", result.stdout)

            result = subprocess.run(
                [
                    "nix",
                    "--extra-experimental-features",
                    "nix-command",
                    "show-config",
                    "--json",
                ],
                env={**env, "NIX_CONFIG": "max-jobs = 2"},
                capture_output=True,
                text=True,
                check=True,
            )
            self.assertEqual(
                json.loads(result.stdout)["access-tokens"]["value"],
                {"github.com": TOKEN},
            )

    def test_just_cleans_stale_environment_before_starting_nix(self):
        with tempfile.TemporaryDirectory() as directory:
            fake_nix = Path(directory) / "nix"
            fake_nix.write_text(
                f"#!{sys.executable}\n"
                "import json, os, sys\n"
                'print(json.dumps([sys.argv[1:], os.environ.get("NIX_CONFIG"), os.environ.get("GH_TOKEN")]))\n'
            )
            fake_nix.chmod(0o700)
            result = subprocess.run(
                ["just", "nixos-rebuild", "dry-build", "inari"],
                cwd=ROOT,
                env={
                    "PATH": f"{directory}:{os.environ['PATH']}",
                    "GH_TOKEN": TOKEN,
                    "NIX_CONFIG": STALE_CONFIG,
                },
                capture_output=True,
                text=True,
                check=True,
            )
            args, config, gh_token = json.loads(result.stdout)
            self.assertIn("--dry-run", args)
            self.assertNotIn(TOKEN, result.stdout)
            self.assertIsNone(gh_token)
            self.assertEqual(
                [line for line in config.splitlines() if line],
                ["max-jobs = 2", "accept-flake-config = true"],
            )
