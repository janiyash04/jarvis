"""Tests for the 2026-07-15 local tier: Ollama provider, briefing, router."""

import unittest
from unittest.mock import patch

from providers.models import AICapability, AIRequest, ModelTier
from providers.ollama import OllamaProvider, generate_text, ollama_available
from security.privacy import ProviderLocation


class OllamaProviderTests(unittest.TestCase):
    def test_capabilities_are_local_text_only(self):
        provider = OllamaProvider()
        self.assertEqual(provider.name, "ollama")
        self.assertIs(provider.capabilities.location, ProviderLocation.LOCAL)
        self.assertIn(AICapability.TEXT, provider.capabilities.capabilities)
        self.assertNotIn(AICapability.TOOLS, provider.capabilities.capabilities)
        self.assertIn(ModelTier.FAST, provider.capabilities.tiers)

    def test_health_is_false_when_server_unreachable(self):
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            healthy, reason = ollama_available()
        self.assertFalse(healthy)
        self.assertIn("OSError", reason)

    def test_generate_text_returns_none_on_failure_never_raises(self):
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            self.assertIsNone(generate_text("hello"))

    def test_provider_generate_raises_so_router_can_fall_through(self):
        provider = OllamaProvider()
        with patch("urllib.request.urlopen", side_effect=OSError("refused")):
            with self.assertRaises(RuntimeError):
                provider.generate(AIRequest("hello"))


class BriefingTests(unittest.TestCase):
    def _compose(self, **overrides):
        import briefing

        patches = {
            "_calendar": lambda: "",
            "_assignments": lambda: "",
            "_reminders": lambda: "",
            "_headlines": lambda: "",
        }
        patches.update(overrides)
        with patch.multiple(briefing, **patches):
            return briefing.get_daily_briefing()

    def test_briefing_always_greets_and_handles_empty_slate(self):
        text = self._compose()
        self.assertTrue(text.startswith(("Good morning", "Good afternoon", "Good evening")))
        self.assertIn("clean slate", text)

    def test_briefing_includes_populated_sections_and_skips_failures(self):
        def boom():
            raise RuntimeError("feed down")

        text = self._compose(
            _headlines=lambda: "In the news: something happened.",
            _reminders=boom,
        )
        self.assertIn("In the news", text)
        self.assertNotIn("clean slate", text)
        self.assertNotIn("feed down", text)

    def test_briefing_lists_are_capped_and_ids_timestamps_dropped(self):
        import briefing
        import reminders

        pending = "#1 at 9:00 AM: gym\n#2 at 1:00 PM: call mom\n#3 at 6:00 PM: groceries"
        with patch.object(reminders, "list_reminders", return_value=pending):
            text = briefing._reminders()
        self.assertEqual(text, "Reminders: 9:00 AM: gym, 1:00 PM: call mom, and 1 more.")

        self.assertEqual(briefing._event_line("Standup — 2026-11-14T09:30:00+05:30"), "Standup at 9:30 AM")
        self.assertEqual(briefing._event_line("Holiday — 2026-11-14"), "Holiday")

    def test_briefing_never_raises(self):
        def boom():
            raise RuntimeError("everything is down")

        text = self._compose(_calendar=boom, _assignments=boom, _reminders=boom, _headlines=boom)
        self.assertTrue(text)


class RouterBriefingIntentTests(unittest.TestCase):
    def test_briefing_phrases_route_locally(self):
        import briefing
        import router

        with patch.object(briefing, "get_daily_briefing", return_value="the briefing"):
            for phrase in (
                "brief me",
                "give me my morning briefing",
                "what's my day look like",
                "daily rundown please",
            ):
                self.assertEqual(router.try_local(phrase), "the briefing", phrase)

    def test_non_briefing_phrases_fall_through(self):
        import router

        for phrase in (
            "briefly explain quantum physics",
            "write a report about jupiter",
            "open youtube",
        ):
            self.assertIsNone(router.try_local(phrase), phrase)


if __name__ == "__main__":
    unittest.main()
