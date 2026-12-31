"""Small service jobs on inari, run against fake commands in a temp directory.

Needs python3, bash, coreutils, findutils, gnugrep, gnused, jq and
util-linux (flock) on PATH.
"""

import importlib.util
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

SERVICES = Path(__file__).resolve().parents[1] / "hosts/nixos/inari/services"


def fake(bin_dir: Path, name: str, body: str) -> None:
    path = bin_dir / name
    path.write_text(f"#!{shutil.which('bash')}\n{body}\n")
    path.chmod(0o755)


def old(path: Path) -> None:
    then = time.time() - 600
    os.utime(path, (then, then))


class SpotifySyncTests(unittest.TestCase):
    def test_rate_limit_is_waited_out_and_fails_after_three_days(self):
        script = SERVICES / "media/spotify-sync/sync.sh"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("client-id", "client-secret", "refresh-token"):
                (root / name).write_text("x")
            bin_dir = root / "bin"
            bin_dir.mkdir()
            calls = root / "calls"
            fake(
                bin_dir,
                "curl",
                f"""echo call >>{calls}
case "$*" in *accounts.spotify.com*) echo '{{"access_token":"t"}}'; exit 0 ;; esac
while (($#)); do [[ $1 != -D ]] || printf 'HTTP/2 429 \\r\nretry-after: 7200\\r\n' >"$2"; shift; done
exit 22""",
            )

            def run():
                return subprocess.run(
                    ["bash", str(script)],
                    check=False,
                    capture_output=True,
                    text=True,
                    env=dict(
                        os.environ,
                        PATH=f"{bin_dir}:{os.environ['PATH']}",
                        STATE_DIR=tmp,
                        MUSIC_DIR=tmp,
                        CREDENTIALS_DIRECTORY=tmp,
                        SOCKSEEK_CONFIG="",
                    ),
                ).returncode

            self.assertEqual(run(), 0)
            until = int((root / "rate-limited-until").read_text())
            self.assertAlmostEqual(until, time.time() + 7200, delta=30)
            asked = calls.read_text()
            self.assertEqual(run(), 0)
            self.assertEqual(calls.read_text(), asked, "no request while waiting")
            since = root / "rate-limited-until.since"
            since.write_text(str(int(time.time()) - 4 * 86400))
            self.assertEqual(run(), 1, "a limit this long needs a look")
            (root / "rate-limited-until").write_text("1")
            self.assertEqual(run(), 1)

    def test_only_completed_searches_advance_the_fingerprint(self):
        script = (SERVICES / "media/spotify-sync/sync.sh").read_text()
        setup, marker, _ = script.partition("# {{{ Spotify API")
        self.assertTrue(marker)
        summary = "Completed: 9 succeeded, 11 failed."
        for status, log, success in [
            (0, "", True),
            (1, summary, True),
            (1, "[cli] " + summary, True),
            (1, "connection failed", False),
            (2, summary, False),
        ]:
            with (
                self.subTest(status=status, log=log),
                tempfile.TemporaryDirectory() as tmp,
            ):
                result = subprocess.run(
                    [
                        "bash",
                        "-c",
                        setup
                        + """
                    sockseek() { echo "$LOG"; return "$STATUS"; }
                    sleep() { command sleep 0.01; }
                    tail() { :; }
                    sync input tracks snapshot
                    exit "$failed"
                    """,
                    ],
                    check=False,
                    env=dict(
                        os.environ,
                        STATE_DIR=tmp,
                        MUSIC_DIR=tmp,
                        CREDENTIALS_DIRECTORY=tmp,
                        SOCKSEEK_CONFIG="",
                        SOCKSEEK_TRACK_HOOK="",
                        LOG=log,
                        STATUS=str(status),
                    ),
                    capture_output=True,
                )
                self.assertEqual(result.returncode, int(not success), result.stderr)
                self.assertEqual((Path(tmp) / "fingerprints/tracks").exists(), success)


class JellyfinPortTests(unittest.TestCase):
    script = SERVICES / "media/jellyfin-port.sh"

    def run_script(self, xml: Path) -> str:
        subprocess.run(["bash", self.script, xml, "8422"], check=True)
        return xml.read_text()

    def test_first_start_gets_the_configured_port(self):
        with tempfile.TemporaryDirectory() as tmp:
            text = self.run_script(Path(tmp) / "network.xml")
        self.assertIn("<InternalHttpPort>8422</InternalHttpPort>", text)
        self.assertIn("<NetworkConfiguration", text)

    def test_existing_file_keeps_its_other_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            xml = Path(tmp) / "network.xml"
            xml.write_text(
                "<NetworkConfiguration>\n  <EnableHttps>true</EnableHttps>\n"
                "  <InternalHttpPort>8096</InternalHttpPort>\n</NetworkConfiguration>\n"
            )
            text = self.run_script(xml)
        self.assertIn("<InternalHttpPort>8422</InternalHttpPort>", text)
        self.assertNotIn("8096", text)
        self.assertIn("<EnableHttps>true</EnableHttps>", text)

    def test_file_without_a_port_gets_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            xml = Path(tmp) / "network.xml"
            xml.write_text(
                "<NetworkConfiguration>\n  <EnableHttps>true</EnableHttps>\n</NetworkConfiguration>\n"
            )
            text = self.run_script(xml)
        self.assertIn("<InternalHttpPort>8422</InternalHttpPort>", text)
        self.assertIn("<EnableHttps>true</EnableHttps>", text)


class PaperlessHandoffTests(unittest.TestCase):
    script = SERVICES / "nextcloud/paperless-handoff.sh"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.data = root / "data"
        self.consume = root / "consume"
        self.state = root / "state"
        self.consume.mkdir()
        self.scans = root / "scans"
        self.occ_fails = root / "occ-fails"
        bin_dir = root / "bin"
        bin_dir.mkdir()
        fake(
            bin_dir,
            "occ",
            f'echo "$*" >>{self.scans}; [[ ! -e {self.occ_fails} ]]',
        )
        self.env = os.environ | {
            "NEXTCLOUD_DATA": str(self.data),
            "INBOX": "Paperless",
            "CONSUME_DIR": str(self.consume),
            "STATE_DIR": str(self.state),
            "OCC": str(bin_dir / "occ"),
        }

    def tearDown(self):
        for path in self.consume.parent.rglob("*"):
            if path.is_dir():
                path.chmod(0o755)
        self.tmp.cleanup()

    def inbox(self, user: str) -> Path:
        path = self.data / user / "files/Paperless"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def drop(self, user: str, name: str, content: str = "scan") -> Path:
        path = self.inbox(user) / name
        path.write_text(content)
        old(path)
        return path

    def run_job(self) -> int:
        return subprocess.run(
            ["bash", self.script], check=False, env=self.env
        ).returncode

    def scanned(self) -> list[str]:
        return self.scans.read_text().splitlines() if self.scans.exists() else []

    def test_moves_old_files_and_rescans(self):
        self.drop("alice", "a.pdf")
        fresh = self.inbox("alice") / "fresh.pdf"
        fresh.write_text("uploading")
        self.assertEqual(self.run_job(), 0)
        self.assertEqual((self.consume / "nextcloud-alice-a.pdf").read_text(), "scan")
        self.assertTrue(fresh.exists())
        self.assertEqual(
            self.scanned(), ["files:scan --path=alice/files/Paperless --quiet"]
        )

    def test_name_collision_keeps_both_files(self):
        (self.consume / "nextcloud-alice-a.pdf").write_text("earlier")
        self.drop("alice", "a.pdf", "later")
        self.assertEqual(self.run_job(), 0)
        self.assertEqual(
            (self.consume / "nextcloud-alice-a.pdf").read_text(), "earlier"
        )
        self.assertEqual(
            (self.consume / "nextcloud-alice-1-a.pdf").read_text(), "later"
        )

    def test_links_stay_out_of_the_consumer(self):
        source = self.drop("alice", "source.pdf")
        (self.inbox("bob") / "linked.pdf").symlink_to(source)
        self.assertEqual(self.run_job(), 0)
        self.assertFalse((self.consume / "nextcloud-bob-linked.pdf").is_symlink())

    def test_failed_move_fails_the_run_after_other_users(self):
        stuck = self.drop("alice", "a.pdf")
        self.drop("bob", "b.pdf")
        # A file in a read-only inbox cannot be moved away.
        self.inbox("alice").chmod(0o555)
        self.assertEqual(self.run_job(), 1)
        self.assertTrue(stuck.exists())
        self.assertTrue((self.consume / "nextcloud-bob-b.pdf").exists())

    def test_failed_scan_is_retried_with_an_empty_inbox(self):
        self.drop("alice", "a.pdf")
        self.occ_fails.touch()
        self.assertEqual(self.run_job(), 1)
        self.assertTrue((self.consume / "nextcloud-alice-a.pdf").exists())
        self.occ_fails.unlink()
        self.assertEqual(self.run_job(), 0)
        self.assertEqual(len(self.scanned()), 2)
        # Owed scan done: an empty inbox costs no further scans.
        self.assertEqual(self.run_job(), 0)
        self.assertEqual(len(self.scanned()), 2)


def load_report():
    spec = importlib.util.spec_from_file_location(
        "report", SERVICES / "daily-report/report.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class DailyReportDeadlineTests(unittest.TestCase):
    def setUp(self):
        self.report = load_report()
        self.clock = FakeClock()
        self.published = []
        self.timeouts = []
        env = {
            "PROMETHEUS_URL": "http://prometheus",
            "LOKI_URL": "http://loki",
            "NTFY_URL": "http://ntfy",
            "NTFY_TOPIC": "alerts",
        }
        self.saved_env = os.environ.copy()
        os.environ.update(env)

        def get_json(url, timeout):
            self.timeouts.append(timeout)
            self.clock.now += timeout  # every query waits out its timeout
            raise TimeoutError("timed out")

        def publish(env, title, message, priority, timeout):
            self.published.append((message, timeout))

        self.report.get_json = get_json
        self.report.publish = publish

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.saved_env)

    def test_slow_queries_leave_time_for_delivery_and_skip_summary(self):
        summaries = []
        self.report.summarize = lambda *args, **kwargs: summaries.append(args)
        deadline = self.report.Deadline(self.report.TIME_LIMIT, self.clock)
        self.report.main(deadline)
        self.assertEqual(summaries, [])
        self.assertEqual(len(self.published), 1)
        message, timeout = self.published[0]
        self.assertIn("Keine KI-Zusammenfassung (Zeitlimit)", message)
        self.assertLessEqual(self.clock.now, self.report.TIME_LIMIT - timeout)
        self.assertGreaterEqual(timeout, 1)
        self.assertLessEqual(sum(self.timeouts), self.report.TIME_LIMIT)

    def test_summary_gets_only_the_time_left(self):
        self.report.get_json = lambda url, timeout: {"data": {"result": []}}
        seen = []

        def summarize(facts, env, timeout):
            seen.append(timeout)
            return "alles gut"

        self.report.summarize = summarize
        self.clock.now = 0
        deadline = self.report.Deadline(100, self.clock)
        self.report.main(deadline)
        self.assertEqual(seen, [100 - self.report.DELIVERY_SECONDS])
        self.assertIn("alles gut", self.published[0][0])

    def test_bounded_stops_a_call_that_ignores_its_timeout(self):
        start = time.monotonic()
        with self.assertRaises(TimeoutError):
            self.report.bounded(0.2, lambda timeout: time.sleep(5))
        self.assertLess(time.monotonic() - start, 2)


class MorningReportTests(unittest.TestCase):
    def setUp(self):
        self.report = load_report()
        self.agenda = sys.modules["agenda"]
        self.now = datetime(2027, 1, 5, 7, 30, tzinfo=ZoneInfo("Europe/Berlin"))

    def test_events_are_local_sorted_and_free_of_alarm_titles(self):
        ics = "\r\n".join(
            [
                "BEGIN:VCALENDAR",
                "BEGIN:VEVENT",
                "DTSTART:20270105T163000Z",
                "SUMMARY:Gruppe\\, Halle",
                "  2",
                "BEGIN:VALARM",
                "SUMMARY:Alarm",
                "END:VALARM",
                "END:VEVENT",
                "BEGIN:VEVENT",
                "DTSTART;TZID=Europe/Berlin:20270105T080000",
                "SUMMARY:Mathe",
                "END:VEVENT",
                "BEGIN:VEVENT",
                "DTSTART;VALUE=DATE:20261224",
                "SUMMARY:Ferien",
                "END:VEVENT",
                "BEGIN:VEVENT",
                "DTSTART:20270105T100000Z",
                "STATUS:CANCELLED",
                "SUMMARY:Abgesagt",
                "END:VEVENT",
                "END:VCALENDAR",
            ]
        )
        self.assertEqual(
            sorted(self.agenda.parse_events(ics, self.now)),
            [("", "Ferien"), ("08:00", "Mathe"), ("17:30", "Gruppe, Halle 2")],
        )

    def test_a_day_with_a_clock_change_ends_at_midnight(self):
        now = datetime(2027, 3, 28, 7, 30, tzinfo=ZoneInfo("Europe/Berlin"))
        start, end = self.agenda.day_bounds(now)
        self.assertEqual((start.hour, end.hour, end.day), (0, 0, 29))
        self.assertEqual(end.timestamp() - start.timestamp(), 23 * 3600)

    def test_open_alerts_are_listed_newest_first_and_capped(self):
        alerts = {f"svc{i}/Titel {i}": 10.0 * i for i in range(1, 8)}
        lines = self.report.open_alerts({"open_alert_hours": alerts})
        self.assertEqual(lines[0], "Offen: 7")
        self.assertEqual(lines[1], "• svc1: Titel 1 (seit 10 h)")
        self.assertEqual(lines[5], "• svc5: Titel 5 (seit 2 T.)")
        self.assertEqual(lines[-1], "• und 2 weitere im Lagebild")
        self.assertEqual(self.report.open_alerts({"open_alert_hours": {}}), [])
        self.assertEqual(self.report.open_alerts({"open_alert_hours": "Fehler"}), [])

    def test_tasks_show_urgent_and_overdue_first(self):
        def task(content, date, priority=1):
            return {"content": content, "due": {"date": date}, "priority": priority}

        now = self.now
        day = now.date().isoformat()
        found = [
            task("Heute", f"{day}T18:00:00"),
            task("Alt", "2020-01-01"),
            task("Dringend", day, 4),
        ]
        lines = sys.modules["todoist"].lines
        self.assertEqual(
            lines(found, now),
            ["☐ Dringend", "☐ Alt (überfällig)", "☐ Heute"],
        )
        self.assertEqual(lines(found * 3, now)[-1], "☐ und 4 weitere")
        self.assertEqual(lines([], now), [])

    def test_unreadable_todoist_does_not_stop_the_report(self):
        deadline = self.report.Deadline(60)
        self.assertEqual(
            self.report.due_tasks({"TODOIST_TOKEN_FILE": "/nonexistent"}, deadline),
            ["Aufgaben: Todoist nicht lesbar"],
        )
        self.assertEqual(self.report.due_tasks({}, deadline), [])

    def test_unreadable_calendar_does_not_stop_the_report(self):
        env = {"CALDAV_URL": "http://127.0.0.1:9", "CALDAV_PASSWORD_FILE": "/missing"}
        deadline = self.report.Deadline(60)
        self.assertEqual(
            self.report.today(env, deadline), ["Heute: Kalender nicht lesbar"]
        )
        self.assertEqual(self.report.today({}, deadline), [])


class SpotifyTagQueueTests(unittest.TestCase):
    script = SERVICES / "media/spotify-sync/tag.sh"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.music = root / "music"
        self.state = root / "state"
        self.music.mkdir()
        self.state.mkdir()
        (self.state / "beets-backfilled").touch()
        retag = root / "retag"
        retag.touch()
        self.log = root / "beet.log"
        self.release = root / "release"
        bin_dir = root / "bin"
        bin_dir.mkdir()
        # Blocks on a path containing BLOCK until the test releases it.
        fake(
            bin_dir,
            "beet",
            f"""echo "$*" >>{self.log}
if [[ -n ${{BLOCK:-}} && $* == *import*$BLOCK* ]]; then
	touch {root}/blocked
	for _ in $(seq 100); do [[ -e {self.release} ]] && exit 1; sleep 0.1; done
fi
if [[ -n ${{FAIL_LS:-}} && $* == *" ls "* ]]; then exit 1; fi
exit 0""",
        )
        fake(bin_dir, "curl", "exit 22")
        for name in ("resolve", "mixes", "art", "covers"):
            fake(bin_dir, f"spotify-sync-{name}", "exit 0")
        self.blocked = root / "blocked"
        self.env = os.environ | {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "MUSIC_DIR": str(self.music),
            "STATE_DIR": str(self.state),
            "BEETS_CONFIG": "beets.yaml",
            "BEETS_SPOTIFY_CONFIG": "beets-spotify.yaml",
            "BEETSDIR": str(self.state / "beets"),
            "RETAG_LIST": str(retag),
        }

    def tearDown(self):
        self.release.touch()
        self.tmp.cleanup()

    def song(self, name: str) -> Path:
        path = self.music / name
        path.write_text("audio")
        return path

    def queue(self, *lines: str) -> None:
        with open(self.state / "beets-queue", "a") as handle:
            handle.writelines(line + "\n" for line in lines)

    def run_tag(self, **env) -> None:
        subprocess.run(
            ["bash", self.script], env=self.env | env, check=True, capture_output=True
        )

    def queued(self) -> str:
        path = self.state / "beets-queue"
        return path.read_text() if path.exists() else ""

    def failed(self) -> str:
        path = self.state / "beets-failed"
        return path.read_text() if path.exists() else ""

    def test_metadata_failure_counts_towards_the_attempt_limit(self):
        song = self.song("a.mp3")
        self.queue(f"deezer\t123\t{song}")
        for attempt in (1, 2):
            self.run_tag()
            self.assertEqual(self.queued(), f"deezer\t123\t{song}\t{attempt}\n")
        self.run_tag()
        self.assertEqual(self.queued(), "")
        self.assertEqual(self.failed(), f"deezer\t123\t{song}\n")

    def test_failed_lookup_after_spotify_match_is_retried(self):
        song = self.song("b.mp3")
        self.queue(f"track\tspotify:track:xyz\t{song}")
        for _ in range(3):
            self.run_tag(FAIL_LS="1")
        self.assertEqual(self.queued(), "")
        self.assertEqual(self.failed(), f"track\tspotify:track:xyz\t{song}\n")

    def test_interrupted_run_resumes_after_finished_entries(self):
        songs = [self.song(f"{n}.mp3") for n in ("one", "two-BLOCK", "three")]
        self.queue(*(f"single\t-\t{song}" for song in songs))
        process = subprocess.Popen(
            ["bash", self.script],
            env=self.env | {"BLOCK": "BLOCK"},
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(100):
            if self.blocked.exists():
                break
            time.sleep(0.05)
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        self.release.touch()
        self.assertEqual((self.state / "beets-queue.progress").read_text(), "1\n")
        self.log.write_text("")
        self.run_tag()
        imports = [x for x in self.log.read_text().splitlines() if " import " in x]
        self.assertEqual(len(imports), 2)
        self.assertNotIn("one.mp3", "".join(imports))
        self.assertFalse((self.state / "beets-queue.progress").exists())
        self.assertFalse((self.state / "beets-queue.work").exists())


if __name__ == "__main__":
    unittest.main()
