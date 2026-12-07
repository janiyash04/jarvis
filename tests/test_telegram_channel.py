"""Telegram channel: owner-only, confirmation-preserving (2026-10-08)."""

import os
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import telegram_channel as tg


class FakeHTTP:
    def __init__(self):
        self.sent = []

    def post(self, url, json=None, timeout=None):
        self.sent.append((url.rsplit("/", 1)[-1], json))

        class R:
            def json(self_inner):
                return {"ok": True, "result": []}
        return R()


def _update(chat_id, text):
    return {"update_id": 1, "message": {"chat": {"id": chat_id}, "text": text}}


class TelegramTests(unittest.TestCase):
    def setUp(self):
        self.http = FakeHTTP()
        tg._http = self.http
        self.settings = mock.patch.object(tg, "_settings", return_value=("tok", "42"))
        self.settings.start()

    def tearDown(self):
        self.settings.stop()
        tg._http = None

    def texts(self):
        return [p["text"] for m, p in self.http.sent if m == "sendMessage"]

    def _wait(self, predicate, timeout=2.0):
        end = time.time() + timeout
        while time.time() < end:
            if predicate():
                return True
            time.sleep(0.01)
        return False

    def test_strangers_are_ignored(self):
        handler = mock.Mock(return_value="hi")
        tg.handle_update(_update(999, "delete my files"), handler)
        handler.assert_not_called()
        self.assertEqual(self.texts(), [])

    def test_pairing_reveals_id_but_does_not_act(self):
        self.settings.stop()
        with mock.patch.object(tg, "_settings", return_value=("tok", "")):
            handler = mock.Mock()
            tg.handle_update(_update(7, "open chrome"), handler)
        self.settings.start()
        handler.assert_not_called()
        self.assertIn("TELEGRAM_OWNER_ID=7", self.texts()[0])

    def test_pairing_code_pairs_once_and_is_consumed(self):
        import os, tempfile
        from pathlib import Path
        self.settings.stop()
        tg._paired_owner = ""
        with mock.patch.object(tg, "_settings", side_effect=lambda: ("tok", tg._paired_owner)), \
             mock.patch.dict(os.environ, {"TELEGRAM_PAIR_CODE": "pair-123"}), \
             tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            env.write_text("GEMINI_API_KEY=x\nTELEGRAM_PAIR_CODE=pair-123\n")
            with mock.patch.object(tg, "__file__", str(Path(tmp) / "telegram_channel.py")):
                tg.handle_update(_update(77, "wrong"), mock.Mock())
                self.assertEqual(tg._paired_owner, "")
                tg.handle_update(_update(77, "pair-123"), mock.Mock())
                self.assertEqual(tg._paired_owner, "77")
                saved = env.read_text()
            self.assertIn("TELEGRAM_OWNER_ID=77", saved)
            self.assertNotIn("TELEGRAM_PAIR_CODE", saved)
            self.assertNotIn("TELEGRAM_PAIR_CODE", os.environ)
        tg._paired_owner = ""
        self.settings.start()

    def test_owner_message_reaches_the_brain_and_replies(self):
        handler = mock.Mock(return_value="It's 5pm.")
        tg.handle_update(_update(42, "what time is it"), handler)
        self.assertTrue(self._wait(lambda: "It's 5pm." in self.texts()))
        handler.assert_called_once_with("what time is it")

    def test_stop_triggers_emergency_stop(self):
        with mock.patch("security.runtime.emergency_stop") as stop:
            tg.handle_update(_update(42, "stop"), mock.Mock())
        stop.trigger.assert_called_once()

    def test_confirmation_needs_an_explicit_yes(self):
        results = {}

        def ask():
            results["answer"] = tg.ask_owner_to_confirm("delete report.txt", timeout=2)

        t = threading.Thread(target=ask)
        t.start()
        self.assertTrue(self._wait(lambda: tg._pending_confirm is not None))
        tg.handle_update(_update(42, "yes do it"), mock.Mock())
        t.join(3)
        self.assertTrue(results["answer"])

    def test_confirmation_no_and_timeout_are_refusals(self):
        results = {}

        def ask():
            results["answer"] = tg.ask_owner_to_confirm("shutdown", timeout=2)

        t = threading.Thread(target=ask)
        t.start()
        self._wait(lambda: tg._pending_confirm is not None)
        tg.handle_update(_update(42, "no"), mock.Mock())
        t.join(3)
        self.assertFalse(results["answer"])
        self.assertFalse(tg.ask_owner_to_confirm("x", timeout=0.05))

    def test_stranger_cannot_answer_a_confirmation(self):
        results = {}

        def ask():
            results["answer"] = tg.ask_owner_to_confirm("send email", timeout=0.3)

        t = threading.Thread(target=ask)
        t.start()
        self._wait(lambda: tg._pending_confirm is not None)
        tg.handle_update(_update(999, "yes"), mock.Mock())
        t.join(2)
        self.assertFalse(results["answer"])

    def test_notify_is_noop_without_config(self):
        self.settings.stop()
        with mock.patch.object(tg, "_settings", return_value=("", "")):
            self.assertFalse(tg.notify("hello"))
        self.settings.start()


if __name__ == "__main__":
    unittest.main()


class RelayModeTests(unittest.TestCase):
    def setUp(self):
        self.http = FakeHTTP()
        tg._http = self.http
        self.settings = mock.patch.object(tg, "_settings", return_value=("tok", "42"))
        self.settings.start()

    def tearDown(self):
        self.settings.stop()
        tg._http = None

    def test_queued_messages_announce_and_reach_the_brain(self):
        seen = []
        handler = lambda text: seen.append(text) or "done"
        with mock.patch("conversation_log.log_turn") as log:
            tg._relay_handle({
                "messages": [{"id": 3, "chat_id": "42", "text": "open spotify", "queued": True}],
                "cloud_turns": [{"role": "user", "text": "hi"}, {"role": "model", "text": "hello"}],
            }, handler)
        deadline = time.time() + 2
        while not seen and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(seen, ["open spotify"])
        texts = [p["text"] for m, p in self.http.sent if m == "sendMessage"]
        self.assertTrue(any("while I was off" in t for t in texts))
        self.assertEqual(log.call_count, 2)

    def test_register_sends_owner_token_and_a_strong_pc_key(self):
        posted = {}

        class R:
            def json(self):
                return {"ok": True, "bot": "b"}

        def post(url, json=None, headers=None, timeout=None):
            posted.update(url=url, json=json, headers=headers)
            return R()

        tg._http = mock.Mock(post=post)
        with mock.patch.dict("os.environ", {"TELEGRAM_RELAY_URL": "https://r.example", "TELEGRAM_RELAY_KEY": "x" * 48}):
            self.assertTrue(tg.relay_register())
        self.assertEqual(posted["url"], "https://r.example/register")
        self.assertEqual(posted["json"]["owner_id"], "42")
        self.assertEqual(posted["json"]["pc_key"], "x" * 48)
        self.assertEqual(posted["headers"]["x-pc-key"], "x" * 48)

    def test_log_tail_filters_http_noise(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "jarvis.log"
            log.write_text(
                "2026-10-08 19:02:27,914 Jarvis: online\n"
                "2026-10-08 19:02:28,000 HTTP Request: POST https://x \"200 OK\"\n"
                "2026-10-08 19:02:29,000 You: hi\n"
            )
            with mock.patch.object(tg, "__file__", str(Path(tmp) / "telegram_channel.py")):
                tail = tg._log_tail()
        self.assertIn("19:02:27,914 Jarvis: online", tail)
        self.assertNotIn("HTTP Request", tail)


class ScreenOverTelegramTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        test = self

        class HTTP:
            def post(self, url, json=None, data=None, files=None, timeout=None):
                method = url.rsplit("/", 1)[-1]
                test.calls.append((method, data or json, files))

                class R:
                    def json(self_inner):
                        if method == "sendPhoto":
                            return {"ok": True, "result": {"message_id": 99}}
                        return {"ok": True}
                return R()

        tg._http = HTTP()
        self.settings = mock.patch.object(tg, "_settings", return_value=("tok", "42"))
        self.settings.start()

    def tearDown(self):
        tg.stop_live()
        self.settings.stop()
        tg._http = None

    def test_screen_command_sends_a_photo(self):
        with mock.patch.object(tg, "capture_screen_jpeg", return_value=(b"jpg", "")):
            tg.handle_update(_update(42, "/screen"), mock.Mock())
            deadline = time.time() + 2
            while not any(c[0] == "sendPhoto" for c in self.calls) and time.time() < deadline:
                time.sleep(0.01)
        photo = [c for c in self.calls if c[0] == "sendPhoto"][0]
        self.assertEqual(photo[2]["photo"][1], b"jpg")

    def test_private_window_is_never_captured(self):
        with mock.patch.object(tg, "_private_window", return_value="Bitwarden"):
            jpeg, reason = tg.capture_screen_jpeg()
        self.assertIsNone(jpeg)
        self.assertIn("private", reason)

    def test_live_view_edits_one_message(self):
        frames = iter([(b"a", ""), (b"b", ""), (b"b", ""), (b"c", "")] + [(b"c", "")] * 50)
        with mock.patch.object(tg, "capture_screen_jpeg", side_effect=lambda **k: next(frames)), \
             mock.patch.object(tg, "_LIVE_INTERVAL", 0.01):
            tg.start_live("42", 0.5)
            time.sleep(0.3)
            tg.stop_live()
        methods = [c[0] for c in self.calls]
        self.assertEqual(methods.count("sendPhoto"), 1)
        self.assertGreaterEqual(methods.count("editMessageMedia"), 2)
        self.assertEqual(methods[-1], "editMessageCaption")  # "Live view ended"

    def test_stale_queued_screen_requests_are_skipped(self):
        seen = []
        tg._relay_handle({"messages": [{"id": 1, "chat_id": "42", "text": "/screen", "queued": True}]},
                         lambda t: seen.append(t) or "x")
        time.sleep(0.1)
        self.assertEqual(seen, [])


def test_wake_mac_prefers_connected_ethernet(monkeypatch):
    import telegram_channel as tc

    rows = [
        ("Wi-Fi", "Intel Wireless-AC", "11-11-11-11-11-11", "\\Device\\Tcpip_x"),
        ("vEthernet (WSL)", "Hyper-V Virtual Ethernet Adapter", "22-22-22-22-22-22", "\\Device\\Tcpip_y"),
        ("Ethernet 2", "Realtek PCIe GbE", "33-33-33-33-33-33", "Media disconnected"),
        ("Ethernet", "Intel I219-V", "aa-bb-cc-dd-ee-ff", "\\Device\\Tcpip_z"),
    ]
    assert tc._pick_wake_mac(rows) == "AA:BB:CC:DD:EE:FF"
    assert tc._pick_wake_mac(rows[:2]) == ""
    monkeypatch.setenv("WAKE_MAC", "12-34-56-78-9a-bc")
    assert tc.wake_mac() == "12:34:56:78:9A:BC"


def test_relay_sync_includes_wake_mac(monkeypatch):
    import telegram_channel as tc

    sent = {}

    class Http:
        def post(self, url, json=None, headers=None, timeout=None):
            sent.update(json)

    monkeypatch.setattr(tc, "_relay_http", lambda: Http())
    monkeypatch.setattr(tc, "_relay_url", lambda: "https://r")
    monkeypatch.setattr(tc, "_relay_key", lambda: "k")
    monkeypatch.setattr(tc, "_profile_text", lambda: "")
    monkeypatch.setattr(tc, "_recent_turns", lambda: [])
    monkeypatch.setenv("WAKE_MAC", "AA:BB:CC:DD:EE:01")
    tc._relay_sync()
    assert sent["wake_mac"] == "AA:BB:CC:DD:EE:01"



# -- live video (2026-11-23: ffmpeg recording) -------------------------------

_REAL_RECORD_CLIP = tg._record_clip  # captured before any test patches it


class LiveVideoTests(unittest.TestCase):
    # 0.12 s of video at 0.05 s/clip -> 3 segments.
    THREE_CLIPS = 0.12 / 60

    def setUp(self):
        self.calls = []
        test = self

        class HTTP:
            def post(self, url, json=None, data=None, files=None, timeout=None):
                method = url.rsplit("/", 1)[-1]
                test.calls.append((method, data or json, files))

                class R:
                    def json(self_inner):
                        if method == "sendPhoto":
                            return {"ok": True, "result": {"message_id": 99}}
                        return {"ok": True}
                return R()

        tg._http = HTTP()
        tg._video_encoder = None
        self.counter = 0
        self.clip_result = (b"mp4data", "")
        self.patches = [
            mock.patch.object(tg, "_settings", return_value=("tok", "42")),
            mock.patch.object(tg, "_VIDEO_SEGMENT_SECONDS", 0.05),
            mock.patch.object(tg, "_VIDEO_POLL", 0.005),
            mock.patch.object(tg, "_private_window", return_value=""),
            mock.patch.object(tg, "_visible_private_title", return_value=""),
            mock.patch.object(tg, "_LIVE_INTERVAL", 0.01),
            mock.patch.object(tg, "_screen_signature", side_effect=self.changing_sig),
            mock.patch.object(tg, "_record_clip", side_effect=self.fake_clip),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        tg.stop_live()
        t = tg._live_thread
        if t is not None:
            t.join(3)
        for p in self.patches:
            p.stop()
        tg._http = None
        tg._video_encoder = None

    def changing_sig(self, *a, **k):
        self.counter += 1
        return self.counter.to_bytes(4, "big")

    def static_sig(self, *a, **k):
        return b"same"

    def fake_clip(self, seconds, stop_check, on_tick=None):
        if stop_check():
            return None, "stopped"
        if on_tick is not None:
            on_tick()
        time.sleep(0.01)
        if stop_check():
            return None, "stopped"
        return self.clip_result

    def videos(self):
        return [(d, f) for m, d, f in self.calls if m == "sendVideo"]

    def texts(self):
        return [d["text"] for m, d, f in self.calls if m == "sendMessage"]

    def wait(self, predicate, timeout=5.0):
        end = time.time() + timeout
        while time.time() < end:
            if predicate():
                return True
            time.sleep(0.01)
        return False

    def join_session(self):
        t = tg._live_thread
        t.join(10)
        self.assertFalse(t.is_alive())

    def run_session(self, minutes=None):
        tg._start_session(tg._live_video_loop, "42", minutes or self.THREE_CLIPS, "t")
        self.join_session()

    def test_sends_one_video_per_changed_clip_then_ended(self):
        self.run_session()
        videos = self.videos()
        self.assertEqual(len(videos), 3)
        for i, (data, files) in enumerate(videos, 1):
            self.assertEqual(data["supports_streaming"], "true")
            self.assertIn(f"{i}/3", data["caption"])
            self.assertEqual(files["video"][1], b"mp4data")
        last_method, last_data, _ = self.calls[-1]
        self.assertEqual(last_method, "sendMessage")
        self.assertIn("ended", last_data["text"])
        self.assertIn("3 clips", last_data["text"])

    def test_private_reason_pauses_once_and_sends_no_video(self):
        self.clip_result = (None, "private")
        self.run_session(0.2 / 60)
        self.assertEqual(self.videos(), [])
        self.assertEqual(sum("paused" in t for t in self.texts()), 1)

    def test_real_record_clip_never_starts_ffmpeg_when_private(self):
        for pw, vt in (("Bitwarden", ""), ("", "Chase - Sign In")):
            with mock.patch("subprocess.Popen") as popen, \
                 mock.patch.object(tg, "_private_window", return_value=pw), \
                 mock.patch.object(tg, "_visible_private_title", return_value=vt):
                self.assertEqual(_REAL_RECORD_CLIP(1, lambda: False), (None, "private"))
                popen.assert_not_called()

    def test_privacy_check_failure_fails_closed(self):
        with mock.patch("subprocess.Popen") as popen, \
             mock.patch.object(tg, "_visible_private_title", side_effect=OSError("no win32")):
            self.assertEqual(tg._private_on_screen(), "privacy check unavailable")
            self.assertEqual(_REAL_RECORD_CLIP(1, lambda: False), (None, "private"))
            popen.assert_not_called()

    def test_static_screen_sends_first_clip_only_and_says_so_once(self):
        with mock.patch.object(tg, "_screen_signature", side_effect=self.static_sig):
            self.run_session()
        self.assertEqual(len(self.videos()), 1)
        self.assertEqual(sum("Nothing on screen is changing" in t for t in self.texts()), 1)

    def test_no_ffmpeg_stops_and_points_to_livephoto(self):
        self.clip_result = (None, "no_ffmpeg")
        self.run_session()
        self.assertEqual(self.videos(), [])
        self.assertTrue(any("/livephoto" in t and "ffmpeg" in t for t in self.texts()), self.texts())

    def test_encode_failed_stops_and_points_to_livephoto(self):
        self.clip_result = (None, "encode_failed")
        self.run_session()
        self.assertEqual(self.videos(), [])
        self.assertTrue(any("/livephoto" in t for t in self.texts()), self.texts())

    def test_repeated_failures_stop_the_session(self):
        self.clip_result = (None, "failed")
        self.run_session(1)  # a full minute would be 1200 clips
        self.assertEqual(self.videos(), [])
        self.assertTrue(any("kept failing" in t and "/livephoto" in t for t in self.texts()), self.texts())

    def test_a_single_failure_is_survivable(self):
        results = iter([(None, "failed"), (b"mp4data", ""), (b"mp4data", ""), (b"mp4data", "")])
        with mock.patch.object(tg, "_record_clip", side_effect=lambda s, c, t=None: next(results)):
            self.run_session()
        self.assertEqual(len(self.videos()), 3)

    def test_oversize_clip_is_skipped(self):
        with mock.patch.object(tg, "_VIDEO_MAX_BYTES", 3):
            self.run_session()
        self.assertEqual(self.videos(), [])
        self.assertTrue(any("too big" in t for t in self.texts()), self.texts())

    def test_stop_live_mid_session_stops_sending(self):
        tg._start_session(tg._live_video_loop, "42", 1, "t")  # ~1200 clips if left alone
        thread = tg._live_thread
        self.assertTrue(self.wait(lambda: len(self.videos()) >= 1))
        tg.stop_live()
        self.assertFalse(thread.is_alive())
        count = len(self.videos())
        time.sleep(0.2)
        self.assertEqual(len(self.videos()), count)
        self.assertLess(count, 1200)
        self.assertTrue(any("stopped" in t for t in self.texts()))

    def test_video_replaces_photo_live_and_vice_versa(self):
        with mock.patch.object(tg, "capture_screen_jpeg", return_value=(b"jpg", "")):
            tg.handle_update(_update(42, "/livephoto 1"), mock.Mock())
            photo_thread = tg._live_thread
            self.assertTrue(photo_thread.is_alive())
            tg.handle_update(_update(42, "/livevideo 1"), mock.Mock())
            video_thread = tg._live_thread
            self.assertIsNot(photo_thread, video_thread)
            self.assertFalse(photo_thread.is_alive())
            self.assertTrue(video_thread.is_alive())
            self.assertTrue(self.wait(lambda: len(self.videos()) >= 1))

            tg.handle_update(_update(42, "/livephoto 1"), mock.Mock())
            photo_thread2 = tg._live_thread
            self.assertFalse(video_thread.is_alive())
            self.assertTrue(photo_thread2.is_alive())
            live_threads = [t for t in threading.enumerate() if t.name.startswith("telegram-live")]
            self.assertEqual(live_threads, [photo_thread2])
        # The replaced video loop must not announce an end/stop of its own.
        self.assertFalse(any(t.startswith("Live video ") and ("ended" in t or "stopped" in t)
                             for t in self.texts()), self.texts())

    def test_command_dispatch(self):
        with mock.patch.object(tg, "start_live_video", return_value="v") as video, \
             mock.patch.object(tg, "start_live", return_value="l") as photo:
            tg.handle_update(_update(42, "/livevideo 2"), mock.Mock())
            self.assertEqual(float(video.call_args[0][1]), 2.0)
            tg.handle_update(_update(42, "/video 4"), mock.Mock())
            self.assertEqual(float(video.call_args[0][1]), 4.0)
            photo.assert_not_called()
            # 2026-11-23: /live is the video now; the photo view is /livephoto
            tg.handle_update(_update(42, "/live 2"), mock.Mock())
            self.assertEqual(float(video.call_args[0][1]), 2.0)
            photo.assert_not_called()
            tg.handle_update(_update(42, "/livephoto 2"), mock.Mock())
            self.assertEqual(photo.call_args[0][1], 2.0)
            self.assertEqual(video.call_count, 3)

    def test_minutes_are_clamped_and_garbage_defaults(self):
        with mock.patch.object(tg, "_start_session") as start:
            tg.handle_update(_update(42, "/livevideo 999"), mock.Mock())
            self.assertEqual(start.call_args[0][2], tg._LIVE_MAX_MINUTES)
            tg.handle_update(_update(42, "/livevideo abc"), mock.Mock())
            self.assertEqual(start.call_args[0][2], 3.0)
            tg.handle_update(_update(42, "/livevideo"), mock.Mock())
            self.assertEqual(start.call_args[0][2], 3.0)
        self.assertEqual(tg._clamp_minutes(0.001), 0.5)
        self.assertEqual(tg._clamp_minutes(float("nan")), 3.0)
        self.assertEqual(tg._clamp_minutes(None), 3.0)

    def test_stream_screen_to_owner_needs_an_owner(self):
        with mock.patch.object(tg, "_settings", return_value=("tok", "")), \
             mock.patch.object(tg, "_start_session") as start:
            self.assertIn("isn't set up", tg.stream_screen_to_owner(2))
        start.assert_not_called()

    def test_stream_screen_to_owner_starts_video_for_owner(self):
        with mock.patch.object(tg, "_start_session") as start:
            msg = tg.stream_screen_to_owner(2)
        self.assertEqual(start.call_args[0][1], "42")
        self.assertIn("Live video", msg)


class FakePopen:
    """Stands in for subprocess.Popen; never runs ffmpeg.

    behaviors maps encoder -> dict(returncode=0, data=b"", hang=False). A hanging
    process keeps raising TimeoutExpired from wait() until terminate()/kill()."""
    behaviors: dict = {}
    instances: list = []
    raise_on_start = None

    def __init__(self, cmd, **kwargs):
        if FakePopen.raise_on_start is not None:
            raise FakePopen.raise_on_start
        self.cmd, self.kwargs = cmd, kwargs
        self.path = cmd[-1]
        self.encoder = cmd[cmd.index("-c:v") + 1]
        self.behavior = dict(returncode=0, data=b"", hang=False)
        self.behavior.update(FakePopen.behaviors.get(self.encoder, {}))
        self.returncode = None
        self.done = False
        self.terminated = self.killed = False
        self.path_existed_at_start = os.path.exists(self.path)
        FakePopen.instances.append(self)

    def _finish(self, code):
        self.done = True
        self.returncode = code

    def wait(self, timeout=None):
        if not self.done:
            if self.behavior["hang"]:
                raise subprocess.TimeoutExpired(self.cmd, timeout)
            if self.behavior["data"]:
                with open(self.path, "wb") as fh:
                    fh.write(self.behavior["data"])
            self._finish(self.behavior["returncode"])
        return self.returncode

    def poll(self):
        return self.returncode if self.done else None

    def terminate(self):
        self.terminated = True
        self._finish(-15)

    def kill(self):
        self.killed = True
        self._finish(-9)


class RecordClipTests(unittest.TestCase):
    def setUp(self):
        FakePopen.behaviors = {}
        FakePopen.instances = []
        FakePopen.raise_on_start = None
        tg._video_encoder = None
        self.patches = [
            mock.patch("subprocess.Popen", FakePopen),
            mock.patch.object(tg, "_VIDEO_POLL", 0.001),
            mock.patch.object(tg, "_private_on_screen", return_value=""),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        tg._video_encoder = None
        FakePopen.raise_on_start = None

    def assertAllTempFilesGone(self):
        self.assertTrue(FakePopen.instances)
        for proc in FakePopen.instances:
            self.assertFalse(os.path.exists(proc.path), proc.path)

    def test_command_line_and_flags(self):
        FakePopen.behaviors = {"libx264": {"data": b"mp4"}}
        self.assertEqual(tg._record_clip(2, lambda: False), (b"mp4", ""))
        proc = FakePopen.instances[0]
        cmd = proc.cmd
        self.assertIn("gdigrab", cmd)
        self.assertEqual(cmd[cmd.index("-movflags") + 1], "+faststart")
        self.assertIn("yuv420p", cmd)
        self.assertEqual(cmd[cmd.index("-t") + 1], "2")
        self.assertIn("scale=1280:720", " ".join(cmd))
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "libx264")
        self.assertTrue(proc.path_existed_at_start)
        self.assertEqual(proc.kwargs["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if os.name == "nt":
            self.assertEqual(proc.kwargs["creationflags"], 0x08000000)
        self.assertEqual(proc.kwargs["stdin"], subprocess.DEVNULL)
        self.assertAllTempFilesGone()

    def test_encoder_fallback_is_cached(self):
        FakePopen.behaviors = {"libx264": {"returncode": 1}, "h264_mf": {"data": b"mp4"}}
        self.assertEqual(tg._record_clip(1, lambda: False), (b"mp4", ""))
        self.assertEqual([p.encoder for p in FakePopen.instances], ["libx264", "h264_mf"])
        self.assertEqual(tg._video_encoder, "h264_mf")
        first_round = list(FakePopen.instances)
        FakePopen.instances = []
        self.assertEqual(tg._record_clip(1, lambda: False), (b"mp4", ""))
        self.assertEqual([p.encoder for p in FakePopen.instances], ["h264_mf"])
        FakePopen.instances = first_round + FakePopen.instances
        self.assertAllTempFilesGone()

    def test_all_encoders_failing_is_encode_failed(self):
        FakePopen.behaviors = {e: {"returncode": 1} for e in tg._VIDEO_ENCODERS}
        self.assertEqual(tg._record_clip(1, lambda: False), (None, "encode_failed"))
        self.assertEqual([p.encoder for p in FakePopen.instances], list(tg._VIDEO_ENCODERS))
        self.assertIsNone(tg._video_encoder)
        self.assertAllTempFilesGone()

    def test_cached_encoder_failing_is_plain_failed(self):
        tg._video_encoder = "libx264"
        FakePopen.behaviors = {"libx264": {"returncode": 1}}
        self.assertEqual(tg._record_clip(1, lambda: False), (None, "failed"))
        self.assertEqual([p.encoder for p in FakePopen.instances], ["libx264"])
        self.assertAllTempFilesGone()

    def test_empty_output_with_exit_zero_is_failed(self):
        tg._video_encoder = "libx264"
        self.assertEqual(tg._record_clip(1, lambda: False), (None, "failed"))
        self.assertAllTempFilesGone()

    def test_missing_ffmpeg_is_no_ffmpeg_and_cleans_up(self):
        FakePopen.raise_on_start = FileNotFoundError("ffmpeg")
        made = []
        real_mkstemp = tempfile.mkstemp

        def spy(*a, **k):
            fd, path = real_mkstemp(*a, **k)
            made.append(path)
            return fd, path

        with mock.patch("tempfile.mkstemp", side_effect=spy):
            self.assertEqual(tg._record_clip(1, lambda: False), (None, "no_ffmpeg"))
        self.assertEqual(len(made), 1)
        self.assertFalse(os.path.exists(made[0]))

    def test_private_window_appearing_mid_recording_kills_and_discards(self):
        FakePopen.behaviors = {"libx264": {"hang": True, "data": b"secret"}}
        answers = iter(["", ""])  # pre-check ok, first poll ok, then private forever
        with mock.patch.object(tg, "_private_on_screen", side_effect=lambda: next(answers, "Bitwarden")):
            self.assertEqual(tg._record_clip(30, lambda: False), (None, "private"))
        self.assertTrue(FakePopen.instances[0].terminated)
        self.assertEqual(len(FakePopen.instances), 1)  # no retry with another encoder
        self.assertAllTempFilesGone()

    def test_stop_check_terminates_and_reports_stopped(self):
        FakePopen.behaviors = {"libx264": {"hang": True}}
        calls = {"n": 0}

        def stop():
            calls["n"] += 1
            return calls["n"] >= 3

        self.assertEqual(tg._record_clip(30, stop), (None, "stopped"))
        self.assertTrue(FakePopen.instances[0].terminated)
        self.assertEqual(len(FakePopen.instances), 1)
        self.assertAllTempFilesGone()

    def test_private_at_final_check_after_exit_discards_the_clip(self):
        FakePopen.behaviors = {"libx264": {"data": b"secret"}}
        answers = iter([""])  # before start ok, after exit private
        with mock.patch.object(tg, "_private_on_screen", side_effect=lambda: next(answers, "Bank - Sign In")):
            self.assertEqual(tg._record_clip(1, lambda: False), (None, "private"))
        self.assertAllTempFilesGone()

    def test_on_tick_runs_while_recording(self):
        FakePopen.behaviors = {"libx264": {"hang": True}}
        ticks = []
        self.assertEqual(tg._record_clip(30, lambda: len(ticks) >= 3, lambda: ticks.append(1)),
                         (None, "stopped"))
        self.assertGreaterEqual(len(ticks), 3)
        self.assertAllTempFilesGone()
