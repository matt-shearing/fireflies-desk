"""End-to-end tests: real HTTP against a mock Fireflies, real files on disk.

Everything (config, ledger, state, key file, downloads) is redirected into a
temp tree before fireflies_desk is imported, so running these never touches the
real setup.
"""

from __future__ import annotations

import atexit
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import mock_fireflies as mock  # noqa: E402

BASE_MS = 1_755_000_000_000

# --- redirect every path before the package is imported ---------------------
TMP = Path(tempfile.mkdtemp(prefix="ffdesk-test-"))
MOCK_SERVER, MOCK_URL = mock.start()
NOTIFY_LOG = TMP / "notify.log"
DOWNLOADS = TMP / "to-be-sorted"

FAKE_BIN = TMP / "bin"
FAKE_BIN.mkdir()
_stub = FAKE_BIN / "notify-send"
# One log line per notification: the body contains newlines, and a multi-line
# log entry would look like several notifications to the assertions below.
_stub.write_text(
    "#!/bin/bash\n"
    'args="$*"\n'
    f'printf "%s\\n" "${{args//$\'\\n\'/ | }}" >> "{NOTIFY_LOG}"\n'
    "exit 0\n"
)
_stub.chmod(0o755)

os.environ.update(
    {
        "FIREFLIES_DESK_API_URL": MOCK_URL,
        "FIREFLIES_DESK_CONFIG_DIR": str(TMP / "config"),
        "FIREFLIES_DESK_DATA_DIR": str(TMP / "data"),
        "FIREFLIES_DESK_STATE_DIR": str(TMP / "state"),
        "FIREFLIES_DESK_KEY_ENV": str(TMP / "secrets" / "env"),
        "FIREFLIES_DESK_KEY_FILE": str(TMP / "secrets" / "key"),
        "PATH": f"{FAKE_BIN}:{os.environ['PATH']}",
    }
)
os.environ.pop("FIREFLIES_API_KEY", None)

from fireflies_desk import api, config, core, render, store  # noqa: E402
from fireflies_desk import server as web  # noqa: E402


@atexit.register
def _cleanup() -> None:
    MOCK_SERVER.shutdown()
    shutil.rmtree(TMP, ignore_errors=True)


class Harness(unittest.TestCase):
    """Base: helpers plus a clean ledger/config for each test class."""

    config, core, render, store, web = config, core, render, store, web
    tmp = TMP
    downloads = DOWNLOADS
    notify_log = NOTIFY_LOG

    @classmethod
    def reset_world(cls, *, keep_key: bool = True) -> None:
        for path in (config.LEDGER_PATH, config.STATE_PATH):
            path.unlink(missing_ok=True)
        if not keep_key:
            config.KEY_ENV_FILE.unlink(missing_ok=True)
            config.KEY_RAW_FILE.unlink(missing_ok=True)
        settings = dict(config.DEFAULTS)
        settings["download_dir"] = str(DOWNLOADS)
        settings["port"] = 8801
        config.save(settings)
        NOTIFY_LOG.write_text("")
        mock.DATASET.clear()

    def notifications(self) -> list[str]:
        if not NOTIFY_LOG.exists():
            return []
        return [line for line in NOTIFY_LOG.read_text().splitlines() if line.strip()]


class TestKeyAndConfig(Harness):
    @classmethod
    def setUpClass(cls):
        cls.reset_world(keep_key=False)

    def test_01_no_key_is_reported_not_crashed(self):
        self.assertEqual(config.api_key(), "")
        result = core.poll()
        self.assertIn("No Fireflies API key", result["error"])
        state = store.read_state()
        self.assertFalse(state["key_configured"])
        self.assertEqual(state["last_error"], "no-api-key")

    def test_02_bad_key_is_rejected_and_not_written(self):
        with self.assertRaises(api.FirefliesError) as ctx:
            core.set_key("nope")
        self.assertTrue(ctx.exception.auth)
        self.assertEqual(config.api_key(), "")

    def test_03_good_key_is_verified_saved_and_chmodded(self):
        path = core.set_key(mock.GOOD_KEY)
        self.assertEqual(config.api_key(), mock.GOOD_KEY)
        self.assertEqual(oct(path.stat().st_mode)[-3:], "600")
        self.assertEqual(oct(path.parent.stat().st_mode)[-3:], "700")

    def test_04_key_file_keeps_other_variables(self):
        path = Path(os.environ["FIREFLIES_DESK_KEY_ENV"])
        path.write_text("OTHER_TOKEN=keepme\nFIREFLIES_API_KEY=old\n")
        core.set_key(mock.GOOD_KEY)
        text = path.read_text()
        self.assertIn("OTHER_TOKEN=keepme", text)
        self.assertIn(f"FIREFLIES_API_KEY={mock.GOOD_KEY}", text)
        self.assertNotIn("=old", text)

    def test_05_masked_key_hides_the_middle(self):
        masked = config.masked_key()
        self.assertNotIn(mock.GOOD_KEY, masked)
        self.assertTrue(masked.startswith(mock.GOOD_KEY[:4]))


class TestPolling(Harness):
    @classmethod
    def setUpClass(cls):
        cls.reset_world(keep_key=False)
        core.set_key(mock.GOOD_KEY)

    def test_10_first_poll_finds_everything_and_notifies_once(self):
        core.set_key(mock.GOOD_KEY)
        mock.DATASET[:] = [
            mock.make_meeting("m1", "Quarterly roadmap review", BASE_MS),
            mock.make_meeting("m2", "Vendor contract call", BASE_MS - 86_400_000),
        ]
        result = core.poll()
        self.assertEqual(result["error"], "")
        self.assertEqual(len(result["new"]), 2)

        time.sleep(0.4)  # notifications are sent from a thread
        notes = self.notifications()
        self.assertEqual(len(notes), 2)
        self.assertIn("New Fireflies recording", notes[0])

        again = core.poll()
        self.assertEqual(len(again["new"]), 0, "a second poll must not re-announce")

    def test_11_new_recording_is_the_only_thing_announced(self):
        self.notify_log.write_text("")
        mock.DATASET.insert(0, mock.make_meeting("m3", "Design sync", BASE_MS + 3_600_000))
        result = core.poll()
        self.assertEqual([m["id"] for m in result["new"]], ["m3"])
        time.sleep(0.4)
        notes = self.notifications()
        self.assertEqual(len(notes), 1)
        self.assertIn("Design sync", notes[0])

    def test_12_silent_meetings_are_recorded_but_never_announced(self):
        self.notify_log.write_text("")
        mock.DATASET.insert(0, mock.make_meeting("m4", "Silent room", BASE_MS + 7_200_000, silent=True))
        result = core.poll()
        self.assertEqual(result["new"], [])
        time.sleep(0.3)
        self.assertEqual(self.notifications(), [])
        self.assertIn("m4", store.load_ledger()["meetings"])

    def test_13_summary_arriving_later_notifies_once(self):
        self.notify_log.write_text("")
        pending = mock.make_meeting("m5", "Late summary call", BASE_MS + 10_800_000, summary=False)
        mock.DATASET.insert(0, pending)
        core.poll()                       # announced as new, summary pending
        time.sleep(0.3)
        self.notify_log.write_text("")

        ready = mock.make_meeting("m5", "Late summary call", BASE_MS + 10_800_000, summary=True)
        mock.DATASET[0] = ready
        result = core.poll()
        self.assertEqual([m["id"] for m in result["summaries_ready"]], ["m5"])
        time.sleep(0.4)
        notes = self.notifications()
        self.assertEqual(len(notes), 1)
        self.assertIn("summary ready", notes[0].lower())

        core.poll()
        time.sleep(0.3)
        self.assertEqual(len(self.notifications()), 1, "summary-ready must not repeat")

    def test_14_api_failure_is_recorded_not_raised(self):
        real = config.api_key()
        os.environ["FIREFLIES_API_KEY"] = "bogus"
        try:
            result = core.poll()
            self.assertNotEqual(result["error"], "")
            self.assertFalse(store.load_ledger()["last_poll_ok"])
        finally:
            os.environ.pop("FIREFLIES_API_KEY", None)
        self.assertEqual(config.api_key(), real)

    def test_15_state_file_feeds_the_applet(self):
        core.poll()
        state = store.read_state()
        self.assertTrue(state["key_configured"])
        self.assertGreater(state["total"], 0)
        self.assertIn("unseen", state)
        self.assertTrue(all("downloaded" in m for m in state["meetings"]))


class TestDownloads(Harness):
    @classmethod
    def setUpClass(cls):
        cls.reset_world(keep_key=False)
        core.set_key(mock.GOOD_KEY)

    def setUp(self):
        core.set_key(mock.GOOD_KEY)
        mock.DATASET[:] = [mock.make_meeting("d1", "Quarterly roadmap review", BASE_MS)]
        core.poll(notify_user=False)

    def test_20_download_writes_both_markdown_files(self):
        result = core.download("d1")
        self.assertEqual(len(result["written"]), 2)
        names = sorted(Path(p).name for p in result["written"])
        self.assertEqual(
            names,
            [
                render.local_date(BASE_MS) + "-quarterly-roadmap-review-summary.md",
                render.local_date(BASE_MS) + "-quarterly-roadmap-review-transcript.md",
            ],
        )
        for path in result["written"]:
            self.assertTrue(Path(path).is_file())
            self.assertGreater(Path(path).stat().st_size, 200)

    def test_21_transcript_has_front_matter_speakers_and_timecodes(self):
        [transcript] = core.download("d1", ["transcript"])["written"]
        text = Path(transcript).read_text()
        self.assertTrue(text.startswith("---\n"))
        self.assertIn('meeting_id: "d1"', text)
        self.assertIn("**Alex:**", text)
        self.assertIn("`[00:00]`", text)
        self.assertIn("Sentence number 1", text)

    def test_22_summary_has_sections_and_links_the_transcript(self):
        [summary] = core.download("d1", ["summary"])["written"]
        text = Path(summary).read_text()
        self.assertIn("## Overview", text)
        self.assertIn("## Action items", text)
        self.assertIn("send the draft", text)
        self.assertIn("[[" + render.local_date(BASE_MS) + "-quarterly-roadmap-review-transcript]]", text)

    def test_23_consecutive_sentences_fold_into_one_paragraph(self):
        meeting = mock.make_meeting("d2", "Monologue", BASE_MS, sentences=0)
        meeting["sentences"] = [
            {"speaker_name": "Alex", "text": "One.", "start_time": 1},
            {"speaker_name": "Alex", "text": "Two.", "start_time": 2},
            {"speaker_name": "Sam", "text": "Three.", "start_time": 3},
        ]
        text = render.render_transcript(meeting)
        self.assertIn("**Alex:** One. Two.", text)
        self.assertEqual(text.count("**Alex:**"), 1)

    def test_23b_empty_results_explain_which_kind_of_empty(self):
        pending = mock.make_meeting("d3", "Still cooking", BASE_MS, summary=False, sentences=0)
        pending["sentences"] = []
        text = render.render_transcript(pending)
        self.assertIn("still processing", text)

        skipped = mock.make_meeting("d4", "Too short", BASE_MS, summary=False, sentences=0)
        skipped["sentences"] = []
        skipped["meeting_info"]["summary_status"] = "skipped"
        text = render.render_summary(skipped)
        self.assertIn("skipped this meeting", text)
        self.assertNotIn("still processing", text)

    def test_24_destination_override_is_honoured(self):
        elsewhere = self.tmp / "elsewhere"
        result = core.download("d1", ["summary"], directory=elsewhere)
        self.assertEqual(Path(result["written"][0]).parent, elsewhere)

    def test_25_split_destinations_are_honoured(self):
        cfg = config.load()
        cfg["transcript_dir"] = str(self.tmp / "transcripts")
        cfg["summary_dir"] = str(self.tmp / "summaries")
        config.save(cfg)
        try:
            written = core.download("d1")["written"]
            parents = sorted(str(Path(p).parent) for p in written)
            self.assertEqual(parents, [str(self.tmp / "summaries"), str(self.tmp / "transcripts")])
        finally:
            cfg["transcript_dir"] = ""
            cfg["summary_dir"] = ""
            config.save(cfg)

    def test_26_redownload_overwrites_its_own_file(self):
        first = core.download("d1", ["summary"])["written"][0]
        second = core.download("d1", ["summary"])["written"][0]
        self.assertEqual(first, second)

    def test_27_a_foreign_file_with_the_same_name_is_never_clobbered(self):
        cfg = config.load()
        target = Path(cfg["download_dir"])
        target.mkdir(parents=True, exist_ok=True)
        clash = target / (render.local_date(BASE_MS) + "-clashing-title-summary.md")
        clash.write_text("PRECIOUS USER FILE")

        mock.DATASET.append(mock.make_meeting("d9", "Clashing title", BASE_MS))
        core.poll(notify_user=False)
        written = core.download("d9", ["summary"])["written"][0]

        self.assertNotEqual(Path(written), clash)
        self.assertEqual(clash.read_text(), "PRECIOUS USER FILE")
        self.assertIn("d9", Path(written).name)

    def test_28_downloading_marks_the_meeting_seen(self):
        core.mark_seen("d1")  # ensure known state
        ledger = store.load_ledger()
        core.download("d1", ["summary"])
        ledger = store.load_ledger()
        self.assertTrue(ledger["meetings"]["d1"]["seen"])
        self.assertIn("summary", ledger["meetings"]["d1"]["downloads"])

    def test_29_auto_download_saves_new_meetings_without_being_asked(self):
        cfg = config.load()
        cfg["auto_download"] = True
        cfg["download_dir"] = str(self.tmp / "auto")
        config.save(cfg)
        try:
            mock.DATASET.append(mock.make_meeting("auto1", "Auto saved call", BASE_MS + 60_000))
            core.poll(notify_user=False)
            files = sorted(p.name for p in (self.tmp / "auto").glob("*.md"))
            self.assertEqual(len(files), 2, files)
        finally:
            cfg["auto_download"] = False
            cfg["download_dir"] = str(self.downloads)
            config.save(cfg)


class TestWebApi(Harness):
    @classmethod
    def setUpClass(cls):
        cls.reset_world(keep_key=False)
        core.set_key(mock.GOOD_KEY)
        mock.DATASET[:] = [mock.make_meeting("w1", "Web api call", BASE_MS)]
        settings = config.load()
        settings["download_dir"] = str(TMP / "web-dl")
        config.save(settings)
        cls.httpd = web.Server(("127.0.0.1", 8801))
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:8801"
        for _ in range(50):
            try:
                urllib.request.urlopen(cls.base + "/api/health", timeout=1).read()
                break
            except OSError:
                time.sleep(0.05)

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=10) as response:
            return json.loads(response.read())

    def post(self, path, payload):
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_30_index_and_assets_are_served(self):
        with urllib.request.urlopen(self.base + "/", timeout=5) as response:
            html = response.read().decode()
        self.assertIn("<title>Fireflies Desk</title>", html)
        for asset in ("/app.js", "/style.css", "/icon.svg"):
            with urllib.request.urlopen(self.base + asset, timeout=5) as response:
                self.assertEqual(response.status, 200)
                self.assertGreater(len(response.read()), 100)

    def test_31_path_traversal_is_refused(self):
        request = urllib.request.Request(self.base + "/../../etc/passwd")
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                body = response.read().decode()
            self.assertNotIn("root:", body)
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 404)

    def test_32_foreign_host_header_is_refused(self):
        request = urllib.request.Request(self.base + "/api/state", headers={"Host": "evil.example.com"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(ctx.exception.code, 403)

    def test_33_state_endpoint_describes_everything_the_ui_needs(self):
        state = self.get("/api/state")
        for key in ("meetings", "config", "presets", "status"):
            self.assertIn(key, state)
        self.assertTrue(state["status"]["key_configured"])
        self.assertNotIn(mock.GOOD_KEY, json.dumps(state), "the raw key must never reach the browser")

    def test_34_refresh_then_download_then_seen(self):
        status, refreshed = self.post("/api/refresh", {"notify": False})
        self.assertEqual(status, 200)
        self.assertTrue(refreshed["ok"])

        status, result = self.post("/api/download", {"id": "w1", "kinds": ["transcript", "summary"]})
        self.assertEqual(status, 200)
        self.assertEqual(len(result["written"]), 2)
        for path in result["written"]:
            self.assertTrue(Path(path).is_file())

        status, seen = self.post("/api/seen", {"all": True})
        self.assertEqual(status, 200)
        self.assertEqual(seen["state"]["status"]["unseen"], 0)

    def test_35_config_changes_persist_and_come_back(self):
        status, result = self.post("/api/config", {"config": {"poll_interval_minutes": 42, "notify": False}})
        self.assertEqual(status, 200)
        self.assertEqual(result["state"]["config"]["poll_interval_minutes"], 42)
        self.assertFalse(result["state"]["config"]["notify"])
        self.assertEqual(config.load()["poll_interval_minutes"], 42)
        self.post("/api/config", {"config": {"poll_interval_minutes": 10, "notify": True}})

    def test_36_config_rejects_junk_values_and_unknown_keys(self):
        status, result = self.post("/api/config", {"config": {"poll_interval_minutes": 999999, "nonsense": "x"}})
        self.assertEqual(status, 200)
        self.assertEqual(result["state"]["config"]["poll_interval_minutes"], 1440)
        self.assertNotIn("nonsense", result["state"]["config"])
        self.post("/api/config", {"config": {"poll_interval_minutes": 10}})

    def test_37_bad_key_through_the_api_is_a_clean_401(self):
        status, result = self.post("/api/key", {"key": "rubbish"})
        self.assertEqual(status, 401)
        self.assertFalse(result["ok"])
        self.assertEqual(config.api_key(), mock.GOOD_KEY, "a bad key must not overwrite a good one")

    def test_38_unknown_meeting_download_fails_cleanly(self):
        status, result = self.post("/api/download", {"id": "does-not-exist"})
        self.assertEqual(status, 502)
        self.assertFalse(result["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
