import argparse
import json
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path

PHASE = "initialization"


def ssh_args(key, known_hosts, command):
    return [
        "ssh",
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        "-o",
        f"UserKnownHostsFile={known_hosts}",
        "-o",
        "StrictHostKeyChecking=yes",
        "-i",
        str(key),
        "--",
        "agent@10.231.0.2",
        shlex.join(command),
    ]


def run_remote(key, known_hosts, command, *, input=None, check=True):
    return subprocess.run(
        ssh_args(key, known_hosts, command),
        input=input,
        text=True,
        capture_output=True,
        check=check,
    )


def wait_cloud_init(key, known_hosts):
    result = run_remote(
        key,
        known_hosts,
        ["sudo", "cloud-init", "status", "--wait", "--format", "json"],
        check=False,
    )
    if result.returncode != 0:
        status = json.loads(result.stdout)
        errors = status.get("errors", [])
        # Cloud-init retains historical errors after a successful module retry.
        # Recover only our original Noble package-name mistake; other failures
        # must still stop bootstrap rather than being hidden by readiness checks.
        if not (
            status.get("status") == "error"
            and len(errors) == 1
            and "PackageInstallerError" in errors[0]
            and "{'libatk-bridge2.0-0'}" in errors[0]
        ):
            raise RuntimeError("Cloud-init did not complete successfully")
        run_remote(
            key,
            known_hosts,
            ["sudo", "apt-get", "install", "-y", "libatk-bridge2.0-0t64"],
        )
        print(
            "Recovered legacy Noble package error; cloud-init retains its historical error",
            flush=True,
        )
    # Noble's package post-install starts the daemon before the socket. Starting
    # the socket while that daemon runs fails, so converge on socket activation.
    active = run_remote(
        key,
        known_hosts,
        ["systemctl", "is-active", "--quiet", "nix-daemon.socket"],
        check=False,
    )
    if active.returncode != 0:
        run_remote(
            key, known_hosts, ["sudo", "systemctl", "stop", "nix-daemon.service"]
        )
        run_remote(
            key, known_hosts, ["sudo", "systemctl", "reset-failed", "nix-daemon.socket"]
        )
        run_remote(
            key,
            known_hosts,
            ["sudo", "systemctl", "enable", "--now", "nix-daemon.socket"],
        )
    run_remote(
        key, known_hosts, ["systemctl", "is-active", "--quiet", "nix-daemon.socket"]
    )


def install_tools(key, known_hosts, package):
    current = run_remote(
        key, known_hosts, ["readlink", "-f", "/opt/t3code-tools"], check=False
    )
    if current.returncode == 0 and current.stdout.strip() == package:
        run_remote(
            key,
            known_hosts,
            ["sudo", "ln", "-sfn", package, "/nix/var/nix/gcroots/t3code-tools"],
        )
        return False
    closure = subprocess.check_output(["nix-store", "-qR", package], text=True)
    export = subprocess.Popen(
        ["nix-store", "--export", *closure.splitlines()], stdout=subprocess.PIPE
    )
    try:
        subprocess.run(
            ssh_args(key, known_hosts, ["sudo", "nix-store", "--import"]),
            stdin=export.stdout,
            check=True,
        )
    finally:
        export.stdout.close()
        if export.wait() != 0:
            raise RuntimeError("Nix closure export failed")
    current = run_remote(
        key, known_hosts, ["readlink", "-f", "/opt/t3code-tools"], check=False
    )
    if current.returncode == 0 and current.stdout.strip() == package:
        return False
    run_remote(key, known_hosts, ["sudo", "ln", "-sfn", package, "/opt/t3code-tools"])
    run_remote(
        key,
        known_hosts,
        ["sudo", "ln", "-sfn", package, "/nix/var/nix/gcroots/t3code-tools"],
    )
    # The previous bundle just lost its root. Without a collection every update
    # stayed behind: the guest held 13 bundles and filled 98% of its disk.
    run_remote(key, known_hosts, ["sudo", "nix-store", "--gc"])
    return True


def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--known-hosts", type=Path, required=True)
    parser.add_argument("--package", required=True)
    parser.add_argument("--home", type=Path, required=True)
    return parser.parse_args()


def main():
    global PHASE
    args = parse_args()
    # t3code-test runs as the pilot and reads the key from here.
    connection = args.home / ".local/state/t3code-vm"
    connection.mkdir(parents=True, exist_ok=True, mode=0o700)
    for source, name in [(args.key, "ssh_key"), (args.known_hosts, "known_hosts")]:
        temporary = connection / (name + ".new")
        shutil.copyfile(source, temporary)
        temporary.chmod(0o600)
        os.replace(temporary, connection / name)
    PHASE = "guest-ssh"
    for _attempt in range(90):
        ready = run_remote(args.key, args.known_hosts, ["true"], check=False)
        if ready.returncode == 0:
            break
        time.sleep(5)
    else:
        raise RuntimeError("Guest SSH did not become ready")
    PHASE = "cloud-init"
    wait_cloud_init(args.key, args.known_hosts)
    PHASE = "tooling-import"
    install_tools(args.key, args.known_hosts, args.package)
    run_remote(
        args.key,
        args.known_hosts,
        ["/opt/t3code-tools/bin/t3code-test-workspace", "status"],
    )


if __name__ == "__main__":
    try:
        main()
    except (
        subprocess.SubprocessError,
        OSError,
        ValueError,
        KeyError,
        RuntimeError,
    ) as error:
        raise SystemExit(f"T3 VM bootstrap failed during {PHASE}: {error}") from None
