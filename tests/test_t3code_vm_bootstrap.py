import importlib.util
import json
import shlex
import unittest
from pathlib import Path
from unittest import mock

MODULE = Path(__file__).parents[1] / "hosts/nixos/inari/services/t3code/vm/bootstrap.py"
SPEC = importlib.util.spec_from_file_location("t3code_vm_bootstrap", MODULE)
bootstrap = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bootstrap)


class BootstrapTests(unittest.TestCase):
    def test_cloud_init_recovers_only_the_known_legacy_package_failure(self):
        error = "PackageInstallerError(\"Failed packages: {'libatk-bridge2.0-0'}\")"
        failed = mock.Mock(
            returncode=1, stdout=json.dumps({"status": "error", "errors": [error]})
        )
        okay = mock.Mock(returncode=0, stdout="")
        with mock.patch.object(
            bootstrap, "run_remote", side_effect=[failed, okay, okay, okay]
        ) as remote:
            bootstrap.wait_cloud_init(Path("/key"), Path("/known"))
        self.assertEqual(
            remote.call_args_list[1].args[2],
            ["sudo", "apt-get", "install", "-y", "libatk-bridge2.0-0t64"],
        )
        for errors in [["network failed"], [error, "another failure"]]:
            failed.stdout = json.dumps({"status": "error", "errors": errors})
            with mock.patch.object(
                bootstrap, "run_remote", return_value=failed
            ) as remote:
                with self.assertRaises(RuntimeError):
                    bootstrap.wait_cloud_init(Path("/key"), Path("/known"))
                self.assertEqual(remote.call_count, 1)

    def test_new_tool_bundle_collects_the_previous_one(self):
        old = mock.Mock(returncode=0, stdout="/nix/store/old-t3code-tools\n")
        with (
            mock.patch.object(bootstrap, "run_remote", return_value=old) as remote,
            mock.patch.object(
                bootstrap.subprocess, "check_output", return_value="/nix/store/new\n"
            ),
            mock.patch.object(bootstrap.subprocess, "Popen") as popen,
            mock.patch.object(bootstrap.subprocess, "run"),
        ):
            popen.return_value.wait.return_value = 0
            changed = bootstrap.install_tools(
                Path("/key"), Path("/known"), "/nix/store/new"
            )
        self.assertTrue(changed)
        self.assertEqual(
            remote.call_args_list[-1].args[2], ["sudo", "nix-store", "--gc"]
        )

    def test_ssh_arguments_keep_values_out_of_shell_and_use_pinning(self):
        command = ["sudo", "echo", "value; $(touch /tmp/unwanted)"]
        args = bootstrap.ssh_args(Path("/key"), Path("/known"), command)
        self.assertIn("StrictHostKeyChecking=yes", args)
        self.assertEqual(shlex.split(args[-1]), command)
        self.assertEqual(args[-3:-1], ["--", "agent@10.231.0.2"])


if __name__ == "__main__":
    unittest.main()
