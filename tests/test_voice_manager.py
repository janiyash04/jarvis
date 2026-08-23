import threading
import time
import unittest

from core import RuntimeState, StateManager, UIMode, VoiceState
from voice_manager import VoiceManager


class MockVoiceBackend:
    def __init__(self):
        self.spoken = []
        self.listened = []
        self.interrupt_first = False
        self.started = threading.Event()
        self.release = threading.Event()
        self.block = False
        self.stop_calls = 0

    def wait_for_wake_word(self):
        return None

    def listen(self, *, timeout, phrase_time_limit):
        self.listened.append((timeout, phrase_time_limit))
        return "hello"

    def speak(self, text):
        self.spoken.append(text)
        self.started.set()
        if self.block:
            self.release.wait(timeout=1)
        return self.interrupt_first and len(self.spoken) == 1

    def stop(self):
        self.stop_calls += 1
        self.release.set()


class VoiceManagerTests(unittest.TestCase):
    def setUp(self):
        self.backend = MockVoiceBackend()
        self.state = StateManager(RuntimeState(ui_mode=UIMode.MINIMIZED))
        self.manager = VoiceManager(self.backend, self.state)

    def tearDown(self):
        self.manager.close()

    def test_microphone_and_voice_state_do_not_change_ui(self):
        self.state.start_session()
        self.assertEqual(
            self.manager.listen(timeout=2, phrase_time_limit=9),
            "hello",
        )
        snapshot = self.state.snapshot()
        self.assertEqual(snapshot.voice_state, VoiceState.LISTENING)
        self.assertEqual(snapshot.ui_mode, UIMode.MINIMIZED)
        self.assertEqual(self.backend.listened, [(2, 9)])

    def test_speech_queue_records_latency(self):
        self.assertFalse(self.manager.speak("one"))
        self.assertEqual(self.backend.spoken, ["one"])
        traces = self.manager.latency_traces()
        self.assertEqual(traces[-1].operation, "speech_playback")
        self.assertGreaterEqual(traces[-1].duration_ms, 0)

    def test_barge_in_clears_stale_queued_speech(self):
        self.backend.block = True
        self.backend.interrupt_first = True
        results = []
        first = threading.Thread(
            target=lambda: results.append(self.manager.speak("first"))
        )
        second = threading.Thread(
            target=lambda: results.append(self.manager.speak("stale"))
        )
        first.start()
        self.assertTrue(self.backend.started.wait(timeout=1))
        second.start()
        deadline = time.time() + 1
        while self.manager.queue_depth() < 2 and time.time() < deadline:
            time.sleep(0.005)
        self.backend.release.set()
        first.join(timeout=1)
        second.join(timeout=1)
        self.assertEqual(self.backend.spoken, ["first"])
        self.assertIn(True, results)
        self.assertEqual(self.state.snapshot().voice_state, VoiceState.INTERRUPTED)

    def test_emergency_stop_clears_queue_but_manager_remains_usable(self):
        self.manager.stop()
        self.assertEqual(self.backend.stop_calls, 1)
        self.backend.release.set()
        self.assertFalse(self.manager.speak("after stop"))
        self.assertIn("after stop", self.backend.spoken)


if __name__ == "__main__":
    unittest.main()
