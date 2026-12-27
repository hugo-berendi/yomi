"""WebDAV protocol smoke test; run only in the isolated test guest."""

import base64
import json
import os
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


def main():
    if "ID=hako" not in Path("/etc/os-release").read_text().splitlines():
        raise SystemExit("Run this service test inside Hako")
    command = json.loads(os.environ["RCLONE_TEST_COMMAND"])
    with tempfile.TemporaryDirectory(prefix="obsidian-sync-", dir=".") as temporary:
        root = Path(temporary).resolve()
        vault = root / "data" / "wiki"
        vault.mkdir(parents=True)
        credentials = root / "htpasswd"
        credentials.write_text(
            "tester:$2a$04$V8vmdQwrx5ORpU9c4aHZYOnPvXFGTHQphB/I2gT2AJYwTDVsJO40a\n"
        )
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        address = f"http://127.0.0.1:{port}"
        auth = "Basic " + base64.b64encode(b"tester:test-only-password").decode()

        def request(method, path, body=None, authenticated=True, **headers):
            if authenticated:
                headers["Authorization"] = auth
            req = urllib.request.Request(
                address + path, data=body, method=method, headers=headers
            )
            with urllib.request.urlopen(req, timeout=5) as response:
                return response.status, response.read()

        with (root / "server.log").open("w") as log:
            process = subprocess.Popen(
                command
                + [
                    "serve",
                    "webdav",
                    "--dir-cache-time",
                    "0s",
                    "--addr",
                    f"127.0.0.1:{port}",
                    "--htpasswd",
                    str(credentials),
                    str(vault.parent),
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            try:
                for _ in range(50):
                    try:
                        request("GET", "/")
                        break
                    except (OSError, urllib.error.URLError):
                        assert process.poll() is None, "rclone exited before serving"
                        time.sleep(0.1)
                else:
                    raise AssertionError("rclone did not become ready")
                try:
                    request("GET", "/wiki/", authenticated=False)
                    raise AssertionError("Anonymous access was accepted")
                except urllib.error.HTTPError as error:
                    assert error.code == 401
                status, listing = request("PROPFIND", "/wiki/", Depth="1")
                assert status == 207 and b"wiki" in listing
                assert request("MKCOL", "/wiki/pages/")[0] == 201
                assert (
                    request("PUT", "/wiki/pages/Phone.md", b"From Obsidian\n")[0] == 201
                )
                assert (vault / "pages" / "Phone.md").read_text() == "From Obsidian\n"
                (vault / "pages" / "Phone.md").write_text("Edited by Hermes\n")
                assert (
                    request("GET", "/wiki/pages/Phone.md")[1] == b"Edited by Hermes\n"
                )
                status, _ = request(
                    "MOVE",
                    "/wiki/pages/Phone.md",
                    Destination=address + "/wiki/pages/Wiki.md",
                )
                assert status == 201 and (vault / "pages" / "Wiki.md").exists()
                assert request("DELETE", "/wiki/pages/Wiki.md")[0] == 204
                assert not (vault / "pages" / "Wiki.md").exists()
                print(
                    "PASS: authenticated WebDAV CRUD/MOVE/PROPFIND and shared Markdown edits"
                )
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    main()
