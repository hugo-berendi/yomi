"""A benign local site for the demonstration test: two forms, submissions logged to a file."""

import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs

LOG = sys.argv[2]

PAGES = {
    "/": """<!doctype html><title>Club portal</title>
<h1>Club portal</h1>
<form method=post action=/signup aria-label="Sign up">
  <label for=name>Full name</label> <input id=name name=name>
  <label for=pw>Password</label> <input id=pw name=password type=password>
  <label for=group>Group</label> <select id=group name=group><option>Wölflinge</option><option>Jupfis</option></select>
  <label><input type=checkbox name=newsletter id=nl> Newsletter</label>
  <button type=submit id=go>Sign up</button>
</form>
<p><a href=/rooms>Book a room</a></p>""",
    "/rooms": """<!doctype html><title>Rooms</title>
<h1>Book a room</h1>
<form method=post action=/book name=booking>
  <label for=room>Room</label> <input id=room name=room>
  <label for=day>Day</label> <input id=day name=day placeholder=YYYY-MM-DD>
  <button type=submit data-testid=book>Book</button>
</form>""",
}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        page = PAGES.get(self.path.split("?")[0])
        self.send_response(200 if page else 404)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write((page or "not found").encode())

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"] or 0)).decode()
        with open(LOG, "a") as log:
            log.write(json.dumps({"path": self.path, "form": parse_qs(body)}) + "\n")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"<!doctype html><title>Done</title><h1>Thanks</h1>")

    def log_message(self, *_):
        pass


HTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
