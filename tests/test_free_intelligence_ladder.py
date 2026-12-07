"""The free model ladder in gemini_client (2026-10-08).

gemini_client normally can't be imported in tests (it pulls in the audio
stack via context -> voice). The audio modules are stubbed for the import and
sys.modules is restored afterwards so no other test sees the stubs.
"""

import os
import sys
import types
import unittest
from unittest import mock


def _import_gemini_client():
    saved = dict(sys.modules)
    stubs = {}
    pygame = types.ModuleType("pygame")
    pygame.mixer = types.SimpleNamespace(init=lambda: None, music=types.SimpleNamespace(get_busy=lambda: False))
    stubs["pygame"] = pygame
    pyaudio = types.ModuleType("pyaudio")
    pyaudio.PyAudio = object
    pyaudio.paInt16 = 8
    stubs["pyaudio"] = pyaudio
    sr = types.ModuleType("speech_recognition")

    class _Recognizer:
        pause_threshold = 0.8
        non_speaking_duration = 0.5

    sr.Recognizer = _Recognizer
    sr.Microphone = object
    sr.WaitTimeoutError = sr.UnknownValueError = type("E", (Exception,), {})
    stubs["speech_recognition"] = sr
    try:
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test"}):
            sys.modules.update(stubs)
            import gemini_client  # noqa: WPS433
            import voice  # noqa: WPS433
        return gemini_client, voice
    finally:
        # Drop only the stubs and the modules that captured them, so nothing
        # else in the suite ever sees a fake audio stack.
        for name in list(stubs) + ["voice", "context", "gemini_client"]:
            if name in saved:
                sys.modules[name] = saved[name]
            else:
                sys.modules.pop(name, None)


try:
    gc, voice_mod = _import_gemini_client()
except Exception as exc:  # pragma: no cover - environment without deps
    gc = voice_mod = None
    _SKIP = f"gemini_client not importable here: {exc}"
else:
    _SKIP = ""


class R:
    def __init__(self, text):
        self.text = text


@unittest.skipIf(gc is None, _SKIP)
class LadderTests(unittest.TestCase):
    def setUp(self):
        gc._model_cooldown.clear()
        self.calls = []

    def _runner(self, failing: dict):
        def run(prompt, model, *, source="voice", client=None):
            self.calls.append(model if client is None else f"free:{client.provider.name}")
            if model in failing:
                raise gc.ProviderTurnError(failing[model])
            return R(f"answer from {model}")
        return run

    def test_defaults_are_free_models_newest_first(self):
        self.assertEqual(gc.STRONG_MODELS[0], "gemini-3.8-flash")
        self.assertNotIn("gemini-3.1-pro-preview", gc.STRONG_MODELS)
        self.assertEqual(gc.FAST_MODEL, "gemini-3.5-flash-lite")

    def test_strong_quota_walks_down_the_ladder(self):
        failing = {gc.STRONG_MODELS[0]: "429 RESOURCE_EXHAUSTED per minute"}
        with mock.patch.object(gc, "_run_turn", self._runner(failing)):
            reply = gc._ask_strong("why is the sky blue")
        self.assertEqual(reply, f"answer from {gc.STRONG_MODELS[1]}")
        self.assertIn(gc.STRONG_MODELS[0], gc._model_cooldown)

    def test_whole_ladder_exhausted_tries_free_chain_then_fast(self):
        failing = {m: "429 quota per day" for m in gc.STRONG_MODELS}
        with mock.patch.object(gc, "_run_turn", self._runner(failing)), \
             mock.patch.object(gc, "_ask_free_chain", return_value=None) as free:
            reply = gc._ask_strong("explain this")
        free.assert_called()
        self.assertEqual(reply, f"answer from {gc.FAST_MODEL}")

    def test_fast_quota_uses_fallback_fast_model(self):
        if len(gc.FAST_MODELS) < 2:
            self.skipTest("no fast fallback configured")
        failing = {gc.FAST_MODEL: "429 RESOURCE_EXHAUSTED"}
        with mock.patch.object(gc, "_run_turn", self._runner(failing)):
            reply = gc._ask_fast("hi")
        self.assertEqual(reply, f"answer from {gc.FAST_MODELS[1]}")

    def test_all_gemini_out_uses_free_provider(self):
        failing = {m: "429 quota" for m in (*gc.FAST_MODELS, *gc.STRONG_MODELS)}
        with mock.patch.object(gc, "_run_turn", self._runner(failing)), \
             mock.patch.object(gc, "_ask_free_chain", return_value="free answer"):
            self.assertEqual(gc._ask_fast("hi"), "free answer")

    def test_non_quota_error_is_not_swallowed_by_the_ladder(self):
        failing = {gc.FAST_MODEL: "400 INVALID_ARGUMENT"}
        with mock.patch.object(gc, "_run_turn", self._runner(failing)):
            with self.assertRaises(gc.ProviderTurnError):
                gc._ask_fast("hi")
        self.assertEqual(self.calls, [gc.FAST_MODEL])

    def test_direct_mode_falls_back_only_when_primary_fails(self):
        # primary answers -> nothing else is called
        with mock.patch.object(gc, "_run_turn", self._runner({})):
            self.assertEqual(gc._ask_fast("hi"), f"answer from {gc.FAST_MODELS[0]}")
        self.assertEqual(self.calls, [gc.FAST_MODELS[0]])
        # primary times out -> another Gemini model takes the turn
        self.calls.clear()
        failing = {m: "504 DEADLINE_EXCEEDED timed out" for m in gc.FAST_MODELS}
        with mock.patch.object(gc, "_run_turn", self._runner(failing)):
            reply = gc._ask_fast("hi")
        self.assertIn(gc.STRONG_MODELS[0], reply)

    def test_missing_model_is_parked_until_restart(self):
        gc._note_model_failure("ghost", Exception("404 NOT_FOUND"))
        self.assertEqual(gc._ready(["ghost", "real"]), ["real"])

    def test_free_chain_runs_through_the_grounded_turn(self):
        import free_brain
        provider = free_brain.FreeProvider("t", "https://x.invalid", "T_KEY", "m")
        with mock.patch.object(free_brain, "available", return_value=[provider]), \
             mock.patch.object(gc, "_run_turn", self._runner({})):
            reply = gc._ask_free_chain("hello")
        self.assertEqual(self.calls, ["free:t"])
        self.assertEqual(reply, "answer from m")


class FakeStream:
    def __init__(self):
        self.closed = False

    def read(self, n, exception_on_overflow=False):
        return b"\x00\x00" * n

    def stop_stream(self):
        pass

    def close(self):
        self.closed = True


class FakeWakeModel:
    def __init__(self, scores):
        self.scores = list(scores)

    def predict(self, frame):
        return {"hey_jarvis": self.scores.pop(0)}

    def reset(self):
        pass


@unittest.skipIf(voice_mod is None, _SKIP)
class OfflineWakeWordTests(unittest.TestCase):
    def setUp(self):
        self.stream = FakeStream()
        pa = mock.Mock()
        pa.open.return_value = self.stream
        self.patches = [
            mock.patch.object(voice_mod, "_get_pyaudio", return_value=pa),
            mock.patch.object(voice_mod, "_wake_threshold", return_value=0.5),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_wakes_when_score_crosses_threshold_and_releases_mic(self):
        with mock.patch.object(voice_mod, "_load_wake_model", return_value=FakeWakeModel([0.1, 0.2, 0.9])):
            self.assertTrue(voice_mod._wait_for_wake_word_offline())
        self.assertTrue(self.stream.closed)

    def test_missing_engine_falls_back_to_old_loop(self):
        with mock.patch.object(voice_mod, "_load_wake_model", return_value=None):
            self.assertFalse(voice_mod._wait_for_wake_word_offline())

    def test_remote_confirmation_routes_confirm_and_restores(self):
        asked = []
        with voice_mod.remote_confirmation(lambda d: asked.append(d) or True):
            self.assertTrue(voice_mod.confirm("delete x"))
        self.assertEqual(asked, ["delete x"])
        self.assertIsNone(voice_mod._remote_confirmer)


if __name__ == "__main__":
    unittest.main()
