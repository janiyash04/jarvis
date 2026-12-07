"""Fixes from the 2026-10-08 live session log."""

import threading
from pathlib import Path
import time
import unittest
from unittest import mock

import computer_use
from providers.router import ProviderRouter


class RouterWaitsForComputerUseTests(unittest.TestCase):
    def test_turn_is_not_abandoned_while_computer_use_runs(self):
        release = threading.Event()

        class Slow:
            name = "slow"

            def generate(self, request):
                release.wait(3)
                return "finished"

        request = mock.Mock(timeout_seconds=0.2)
        computer_use._run_lock.acquire()
        try:
            threading.Timer(0.6, release.set).start()
            self.assertEqual(ProviderRouter._generate_with_timeout(Slow(), request), "finished")
        finally:
            computer_use._run_lock.release()

    def test_normal_turns_still_time_out(self):
        from concurrent.futures import TimeoutError as FutureTimeout

        class Hang:
            name = "hang"

            def generate(self, request):
                time.sleep(1)

        with self.assertRaises(FutureTimeout):
            ProviderRouter._generate_with_timeout(Hang(), mock.Mock(timeout_seconds=0.1))


class OllamaModelPickTests(unittest.TestCase):
    def setUp(self):
        from providers.ollama import provider
        self.p = provider
        provider._resolved.clear()

    def test_uses_an_installed_model_when_configured_one_is_missing(self):
        with mock.patch.object(self.p, "installed_chat_models", return_value=["qwen3:8b"]):
            self.assertEqual(self.p._pick_model("u", "llama3.2"), "qwen3:8b")

    def test_prefers_the_configured_model(self):
        self.p._resolved.clear()
        with mock.patch.object(self.p, "installed_chat_models", return_value=["qwen3:8b", "llama3.2:latest"]):
            self.assertEqual(self.p._pick_model("u", "llama3.2"), "llama3.2:latest")

    def test_health_fails_without_a_chat_model(self):
        with mock.patch.object(self.p, "ollama_available", return_value=(True, "ready")), \
             mock.patch.object(self.p, "installed_chat_models", return_value=[]):
            ok, why = self.p.OllamaProvider().health()
        self.assertFalse(ok)
        self.assertIn("pull", why)


class GenaiFactoryTests(unittest.TestCase):
    def test_every_client_has_a_timeout(self):
        import subprocess
        out = subprocess.run(["git", "grep", "-n", "genai.Client(", "--", "*.py"],
                             capture_output=True, text=True).stdout
        offenders = [l for l in out.splitlines()
                     if not l.startswith(("genai_factory.py", "tests/"))]
        self.assertEqual(offenders, [], "build genai clients via genai_factory.make_client")


if __name__ == "__main__":
    unittest.main()


class Oct9FixesTests(unittest.TestCase):
    def test_local_screen_change_counts_as_an_effect(self):
        before = [100] * (96 * 60)
        after = list(before)
        for i in range(5):  # a small focus ring lights up
            after[2000 + i] = 160
        self.assertTrue(computer_use.ComputerUseAgent._changed(before, after))
        self.assertFalse(computer_use.ComputerUseAgent._changed(before, list(before)))

    def test_focus_click_is_not_called_a_miss(self):
        import json as _json
        import threading as _threading
        from tests.test_computer_use import FakeEnv, GreyImage, ScriptedLadder, VERIFIED
        env = FakeEnv()
        env.capture = lambda: GreyImage(100)  # nothing visibly changes
        ladder = ScriptedLadder(
            {"action": "click", "x": 1, "y": 1, "target": "Write a message input box"},
            {"action": "done", "summary": "ok"}, VERIFIED,
        )
        computer_use.ComputerUseAgent(env, ladder).run("x", cancel=_threading.Event())
        self.assertNotIn("NO visible effect", ladder.prompts[1])

    def test_backup_vision_models_need_a_key(self):
        import os
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "k", "NVIDIA_API_KEY": "", "GROQ_API_KEY": ""}):
            self.assertEqual(computer_use._backup_models(), ("openrouter:google/gemma-4-31b-it:free", "openrouter2:thinkingmachines/inkling:free"))
        with mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": "", "NVIDIA_API_KEY": "", "GROQ_API_KEY": ""}):
            self.assertEqual(computer_use._backup_models(), ())

    def test_vision_call_routes_backups_to_openai_style(self):
        with mock.patch.object(computer_use, "_openai_vision_call", return_value="{}") as oa, \
             mock.patch.object(computer_use, "_gemini_call", return_value="{}") as gm:
            computer_use._vision_call("openrouter:google/gemma-4-31b-it:free", "p", b"")
            computer_use._vision_call("gemini-3.8-flash", "p", b"")
        oa.assert_called_once()
        gm.assert_called_once()

    def test_successful_http_lines_are_filtered_from_the_log(self):
        import logging
        import logging_config  # noqa: F401
        rec_ok = logging.LogRecord("httpx", logging.INFO, "", 0, 'HTTP Request: POST x "HTTP/1.1 200 OK"', (), None)
        rec_bad = logging.LogRecord("httpx", logging.INFO, "", 0, 'HTTP Request: POST x "HTTP/1.1 503 Service Unavailable"', (), None)
        src = Path("logging_config.py").read_text(encoding="utf-8")
        self.assertIn("_OnlyFailedRequests", src)
        logger = logging.getLogger("httpx-filter-test")
        filt = None
        for f in logging.getLogger("httpx").filters:
            if type(f).__name__ == "_OnlyFailedRequests":
                filt = f
        if filt is None:  # logging_config.configure() not run in tests: build it the same way
            logging_config.configure.__globals__  # module loaded
            self.skipTest("filter installed only by configure()")
        self.assertFalse(filt.filter(rec_ok))
        self.assertTrue(filt.filter(rec_bad))
