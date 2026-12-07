"""Screen watch: opt-in, change-gated, rate-limited, private-window-safe (2026-10-08)."""

import time
import unittest
from unittest import mock

import watch_mode


class Img:
    def __init__(self, level):
        self.level = level

    def convert(self, mode):
        return self

    def resize(self, size):
        return self

    def getdata(self):
        return [self.level] * (24 * 24)


class ScreenWatchTests(unittest.TestCase):
    def setUp(self):
        self.w = watch_mode._WatchMode()
        self.frames = [Img(10)]
        self.described = []
        self.w._capture = lambda: self.frames[0]

        def describe(image, title):
            self.described.append(title)
            return {"summary": f"looking at {title}", "error_visible": False}

        self.w._describe = describe
        self.w._screen_until = time.time() + 600
        self.w._thread = mock.Mock(is_alive=lambda: True)  # pretend running
        self.gap = mock.patch.object(self.w, "_min_gap", return_value=0)
        self.gap.start()

    def tearDown(self):
        self.gap.stop()

    def test_only_changed_screens_are_described(self):
        self.w._observe_screen("VS Code")
        self.w._observe_screen("VS Code")  # identical frame -> no model call
        self.frames[0] = Img(200)
        self.w._observe_screen("VS Code")
        self.assertEqual(len(self.described), 2)
        self.assertIn("looking at VS Code", self.w.timeline())

    def test_rate_limit_between_model_calls(self):
        self.gap.stop()
        with mock.patch.object(self.w, "_min_gap", return_value=3600):
            self.w._observe_screen("A")
            self.frames[0] = Img(250)
            self.w._observe_screen("A")
        self.gap.start()
        self.assertEqual(len(self.described), 1)

    def test_private_windows_are_never_captured(self):
        self.w._capture = mock.Mock(side_effect=AssertionError("captured a private window"))
        self.w._observe_screen("Bitwarden - vault")
        self.assertEqual(self.described, [])

    def test_context_includes_recent_screen_notes(self):
        self.w._observe_screen("Excel")
        with self.w._lock:
            self.w._current_title = "Excel"
        self.assertIn("Recently on screen", self.w.current_context())

    def test_error_on_screen_triggers_one_rate_limited_comment(self):
        spoken = []
        self.w.set_speaker(spoken.append)
        self.w._describe = lambda image, title: {"summary": "Traceback in terminal", "error_visible": True}
        self.w._observe_screen("Terminal")
        self.assertEqual(len(spoken), 1)

    def test_stop_forgets_the_timeline(self):
        self.w._observe_screen("Notes")
        self.w._stop.set()
        with mock.patch.object(type(self.w), "running", new_callable=mock.PropertyMock, return_value=True):
            self.w.stop()
        self.assertEqual(len(self.w._timeline), 0)

    def test_minutes_are_clamped(self):
        w = watch_mode._WatchMode()
        with mock.patch.object(w, "start", return_value=""), mock.patch.object(w, "_panel"):
            w.start_screen(100000)
        self.assertLessEqual(w._screen_until - time.time(), watch_mode._SCREEN_MAX_MINUTES * 60 + 1)


if __name__ == "__main__":
    unittest.main()
