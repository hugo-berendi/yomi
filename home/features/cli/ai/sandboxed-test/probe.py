"""What a command sees inside sandboxed-test. Prints JSON; never reads secret contents.

Run as: sandboxed-test python3 probe.py <real-home> <marker-env-name>
"""

import json
import os
import socket
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

home, marker = sys.argv[1], sys.argv[2]


def attempt(fn):
    try:
        fn()
        return "ok"
    except Exception as exc:  # noqa: BLE001
        return type(exc).__name__


def write_worktree():
    with open("sandbox-probe-output.txt", "w") as f:
        f.write("written inside")


def write_home():
    with open(os.path.join(home, "sandbox-probe-escape"), "w") as f:
        f.write("x")


def connect_public():
    socket.create_connection(("1.1.1.1", 443), timeout=3).close()


def resolve():
    socket.getaddrinfo("api.openai.com", 443)


def loopback_server():
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"local")

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.handle_request, daemon=True).start()
    with socket.create_connection(server.server_address, timeout=3) as s:
        s.sendall(b"GET / HTTP/1.0\r\n\r\n")
        reply = b""
        while chunk := s.recv(1000):
            reply += chunk
        assert reply.endswith(b"local"), reply


def nested_userns():
    os.unshare(os.CLONE_NEWUSER)


def unix_socket(path):
    def go():
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(3)
        s.connect(path)

    return go


result = {
    "write_worktree": attempt(write_worktree),
    "write_home": attempt(write_home),
    "connect_public": attempt(connect_public),
    "resolve_dns": attempt(resolve),
    "loopback_server": attempt(loopback_server),
    "nested_userns": attempt(nested_userns),
    "nix_daemon_socket": attempt(unix_socket("/nix/var/nix/daemon-socket/socket")),
    "user_bus": attempt(unix_socket(f"/run/user/{os.getuid()}/bus")),
    "visible": {
        p: os.path.exists(p)
        for p in [
            home,
            os.path.join(home, ".ssh"),
            os.path.join(home, ".config/sops"),
            os.path.join(home, ".claude"),
            os.path.join(home, ".t3/userdata"),
            os.path.join(home, "projects"),
            "/run/secrets",
            "/run/user",
            "/etc/passwd",
            "/var/lib",
            "/nix/var/nix",
        ]
    },
    "env_marker_present": marker in os.environ,
    "env_keys": sorted(os.environ),
    "pids_visible": len([d for d in os.listdir("/proc") if d.isdigit()]),
    "uid": os.getuid(),
}
print(json.dumps(result, indent=1))
