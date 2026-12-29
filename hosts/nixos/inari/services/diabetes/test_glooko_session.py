"""Synthetic session and authentication recovery checks."""

import json
import tempfile
import unittest
from pathlib import Path

from app import create_app, database, get_state, init_db
from glooko_sync import (
    CHALLENGE_SELECTOR,
    SYNC_STAGES,
    AuthenticationRequired,
    authenticate_page,
    save_credentials,
    sync,
)


class FakeLocator:
    """Just enough of Playwright to say which selectors match a visible element."""

    def __init__(self, page, names):
        self.page, self.names = page, names
        self.first = self

    def filter(self, **_):
        return self

    def or_(self, other):
        return FakeLocator(self.page, self.names | other.names)

    def count(self):
        return len(self.names & self.page.visible)

    def is_visible(self):
        return bool(self.count())

    def wait_for(self, **_):
        if not self.count():
            raise TimeoutError

    def fill(self, _):
        pass

    def click(self):
        self.page.visible = self.page.after_login


class FakePage:
    url = "https://my.glooko.com/users/sign_in"

    def __init__(self, visible, after_login=()):
        self.visible, self.after_login = set(visible), set(after_login)

    def locator(self, selector):
        return FakeLocator(self, {selector})

    def get_by_text(self, _):
        return FakeLocator(self, {"export"})

    def get_by_label(self, _):
        return FakeLocator(self, {"code label"})


class LoginPageTests(unittest.TestCase):
    password = 'input[name="user[password]"]'
    credentials = {"email": "synthetic@example.invalid", "password": "synthetic"}

    def login(self, page, stages=None):
        return authenticate_page(
            page,
            self.credentials,
            allow_login=True,
            progress=None if stages is None else stages.append,
        )

    def test_method_choice_without_code_field_is_a_challenge_not_a_timeout(self):
        with self.assertRaises(AuthenticationRequired):
            self.login(FakePage({self.password}, {CHALLENGE_SELECTOR}))
        with self.assertRaises(AuthenticationRequired):
            self.login(FakePage({CHALLENGE_SELECTOR}))

    def test_timeout_stage_tells_whether_the_login_was_submitted(self):
        for page, expected in (
            (FakePage(()), []),
            (FakePage({self.password}), ["login_result"]),
        ):
            stages = []
            with self.assertRaises(TimeoutError):
                self.login(page, stages)
            self.assertEqual(stages, expected)
            self.assertLessEqual(set(stages), set(SYNC_STAGES))


class SessionTests(unittest.TestCase):
    def test_verification_pauses_automatic_login_until_local_reauthentication(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            init_db(root)
            save_credentials(root, "synthetic@example.invalid", "private-only", "UTC")

            def challenge(_):
                raise AuthenticationRequired()

            self.assertEqual(
                sync(root, fetch=challenge, now=1000), "authentication required"
            )

            def forbidden(_):
                self.fail("must not cause repeated verification emails")

            self.assertEqual(
                sync(root, fetch=forbidden, now=100000), "authentication required"
            )
            payload = b"Type,Timestamp,Glucose (mg/dL)\ncgm,2020-01-01T00:00:00Z,100\n"
            self.assertEqual(
                sync(root, fetch=lambda _: payload, now=100100, interactive=True),
                "synced",
            )
            with database(root) as db:
                self.assertIsNone(get_state(db, "glooko")["error_code"])

    def test_session_is_atomic_private_and_reusable(self):
        from glooko_sync import load_browser_state, save_browser_state

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = {
                "cookies": [
                    {
                        "name": "session",
                        "value": "synthetic-private-cookie",
                        "domain": ".my.glooko.com",
                    }
                ],
                "origins": [],
            }
            save_browser_state(root, state)
            self.assertEqual(
                (root / "glooko-session.json").stat().st_mode & 0o777, 0o600
            )
            self.assertEqual(load_browser_state(root), state)
            self.assertFalse((root / "glooko-session.tmp").exists())

    def test_credentials_update_invalidates_old_session_and_disconnect_removes_it(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = create_app(root)
            client = app.test_client()
            headers = {"Authorization": "Bearer " + (root / "access-token").read_text()}
            session = root / "glooko-session.json"
            session.write_text(json.dumps({"cookies": [], "origins": []}))
            save_credentials(root, "synthetic@example.invalid", "private-only", "UTC")
            self.assertFalse(session.exists())
            session.write_text("{}")
            client.post("/glooko", headers=headers, data={"action": "disconnect"})
            self.assertFalse(session.exists())

    def test_session_keeps_glooko_subdomains_and_discards_third_parties(self):
        from glooko_sync import load_browser_state, save_browser_state

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            save_browser_state(
                root,
                {
                    "cookies": [
                        {
                            "domain": ".eu.my.glooko.com",
                            "name": "session",
                            "value": "synthetic",
                        },
                        {
                            "domain": "other.invalid",
                            "name": "tracker",
                            "value": "exclude",
                        },
                    ],
                    "origins": [
                        {"origin": "https://eu.my.glooko.com", "localStorage": []},
                        {"origin": "https://other.invalid", "localStorage": []},
                    ],
                },
            )
            state = load_browser_state(root)
            self.assertEqual(len(state["cookies"]), 1)
            self.assertEqual(len(state["origins"]), 1)
            self.assertEqual(state["cookies"][0]["domain"], ".eu.my.glooko.com")
