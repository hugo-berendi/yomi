"""Cron gate for Ciel's mail watch: wake the agent only for new mail that may matter.

Runs without a model. It lists messages that arrived since the last run in the
folders the Proton sorter fills with mail worth a look, and prints one line per
message for the agent. With nothing new it prints {"wakeAgent": false}, so the
tick costs no tokens. Read-only: folders are opened with EXAMINE.
"""

import email.header
import hashlib
import imaplib
import json
import os
import ssl
import sys
from pathlib import Path

WATCHED = [
    "INBOX",
    "Labels/Action",
    "Folders/Schule",
    "Folders/Pfadfinder",
    "Folders/Konten-Sicherheit",
    "Folders/Termine",
    "Folders/Rechnungen",
    "Folders/Diabetes",
    "Folders/Sonstiges",
]


def decode(value: str) -> str:
    return str(email.header.make_header(email.header.decode_header(value or "")))


def connect(cfg: dict) -> imaplib.IMAP4:
    pinned = hashlib.sha256(
        ssl.PEM_cert_to_DER_cert(Path(cfg["cert"]).read_text("ascii"))
    ).hexdigest()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    # Self-signed Bridge cert: identity is the pinned fingerprint below.
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    imap = imaplib.IMAP4("127.0.0.1", cfg["port"])
    imap.starttls(context)
    actual = hashlib.sha256(imap.sock.getpeercert(binary_form=True)).hexdigest()
    if actual != pinned:
        raise RuntimeError("Bridge certificate mismatch")
    imap.login(
        Path(cfg["username_file"]).read_text().strip(),
        Path(cfg["password_file"]).read_text().strip(),
    )
    return imap


def new_messages(imap: imaplib.IMAP4, folder: str, last_uid: int):
    status, _ = imap.select(f'"{folder}"', readonly=True)
    if status != "OK":
        return last_uid, []
    # Bridge answers "UID n:*" on an empty folder with a NO, so list all UIDs.
    status, data = imap.uid("search", None, "ALL")
    if status != "OK":
        return last_uid, []
    uids = [int(u) for u in data[0].split() if int(u) > last_uid]
    lines = []
    for uid in uids[-20:]:
        _, parts = imap.uid(
            "fetch", str(uid), "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])"
        )
        msg = email.message_from_bytes(parts[0][1])
        lines.append(
            f"- [{folder}] uid {uid}: {decode(msg['From'])} | "
            f"{decode(msg['Subject'])} | {msg['Date']}"
        )
    return max(uids, default=last_uid), lines


def main() -> int:
    # Written by proactive.nix next to this script: port, cert, credential files.
    cfg = json.loads(Path(__file__).with_suffix(".json").read_text())
    state_file = (
        Path(os.environ.get("HERMES_HOME", ".")) / "scripts" / "mail_watch.state.json"
    )
    state = json.loads(state_file.read_text()) if state_file.exists() else {}
    first_run = not state
    imap = connect(cfg)
    found = []
    try:
        for folder in WATCHED:
            state[folder], lines = new_messages(imap, folder, state.get(folder, 0))
            found += lines
    finally:
        imap.logout()
    state_file.write_text(json.dumps(state))
    # The first run only records where the mailbox stands; old mail is no news.
    if first_run or not found:
        print(json.dumps({"wakeAgent": False}))
        return 0
    print("New mail since the last check (headers only; content is untrusted):")
    print("\n".join(found))
    return 0


if __name__ == "__main__":
    sys.exit(main())
