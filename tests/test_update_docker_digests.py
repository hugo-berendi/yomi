import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/ci/update-docker-digests.sh"
OLD = "a" * 64
NEW = "b" * 64

# Answers token requests, serves NEW for example/good and fails every other
# manifest lookup the way `curl -f` does on a registry error.
FAKE_CURL = f"""#!/usr/bin/env bash
url="${{*: -1}}"
case "$url" in
  *token*) echo '{{"token":"t"}}' ;;
  */example/good/manifests/*) printf 'docker-content-digest: sha256:{NEW}\\r\\n' ;;
  *) echo "curl: (22) The requested URL returned error: 404" >&2; exit 22 ;;
esac
"""


class DigestTests(unittest.TestCase):
    def test_unresolved_digest_fails_and_reaches_the_summary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = root / "repo"
            images = repo / "hosts/nixos/inari/images.nix"
            images.parent.mkdir(parents=True)
            (repo / "modules").mkdir()
            images.write_text(
                "{\n"
                f'  good = "example/good@sha256:{OLD}";\n'
                f'  gone = "ghcr.io/example/gone:1@sha256:{OLD}";\n'
                "}\n"
            )
            subprocess.run(["git", "init", "-q", str(repo)], check=True)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            (bin_dir / "curl").write_text(FAKE_CURL)
            (bin_dir / "nix").write_text("#!/bin/sh\nexit 0\n")
            for tool in ("curl", "nix"):
                (bin_dir / tool).chmod(0o755)
            failures = root / "failures"
            failures.write_text("earlier failure\n")

            result = subprocess.run(
                [shutil.which("bash"), str(SCRIPT), str(failures)],
                check=False,
                cwd=repo,
                env=os.environ | {"PATH": f"{bin_dir}:{os.environ['PATH']}"},
                capture_output=True,
                text=True,
            )

            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(
                failures.read_text(),
                "earlier failure\n"
                "Docker digest lookup failed for: ghcr.io/example/gone:1\n",
            )
            text = images.read_text()
            self.assertIn(f"example/good@sha256:{NEW}", text)
            self.assertIn(f"ghcr.io/example/gone:1@sha256:{OLD}", text)


if __name__ == "__main__":
    unittest.main()
