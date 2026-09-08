"""Routing invariants: tools-capable providers only for actionable work,
and a declared timeout that is actually enforced.
"""

import time
import unittest

from agent.risk import RequestKind, RiskLevel, classify
from core.result import ResultStatus
from providers import (
    AICapability,
    AIRequest,
    ModelTier,
    ProviderCapabilities,
    ProviderRegistry,
    ProviderRouter,
)
from providers.mock import MockProvider
from security import ProviderLocation, ProviderPrivacyPolicy


class TextOnlyLocal(MockProvider):
    capabilities = ProviderCapabilities(
        frozenset({AICapability.TEXT}),
        frozenset({ModelTier.FAST, ModelTier.STRONG}),
        ProviderLocation.LOCAL,
    )


class ToolCapableCloud(MockProvider):
    capabilities = ProviderCapabilities(
        frozenset({AICapability.TEXT, AICapability.TOOLS}),
        frozenset({ModelTier.FAST, ModelTier.STRONG}),
        ProviderLocation.CLOUD,
    )


class SlowProvider(MockProvider):
    capabilities = ProviderCapabilities(
        frozenset({AICapability.TEXT, AICapability.TOOLS}),
        frozenset({ModelTier.FAST}),
        ProviderLocation.CLOUD,
    )

    def generate(self, request):
        time.sleep(3)
        return super().generate(request)


def _router(*providers):
    registry = ProviderRegistry()
    for provider in providers:
        registry.register(provider)
    return ProviderRouter(registry, ProviderPrivacyPolicy())


class ActionableRoutingTests(unittest.TestCase):
    def test_text_only_provider_is_excluded_from_actionable_requests(self):
        local = TextOnlyLocal("ollama", ["I opened Chrome for you."])
        router = _router(local)
        response = router.generate(AIRequest("open chrome", requires_tools=True))
        self.assertEqual(response.status, ResultStatus.FAILED)
        self.assertEqual(response.error_code, "NO_PROVIDER_AVAILABLE")
        self.assertNotIn("opened Chrome", response.text)

    def test_tool_capable_provider_serves_actionable_requests(self):
        router = _router(
            TextOnlyLocal("ollama", ["nope"]),
            ToolCapableCloud("gemini", ["done"]),
        )
        response = router.generate(AIRequest("open chrome", requires_tools=True))
        self.assertEqual(response.provider, "gemini")

    def test_conversational_requests_may_use_the_local_model(self):
        router = _router(TextOnlyLocal("ollama", ["Paris."]))
        response = router.generate(
            AIRequest("what is the capital of france", requires_tools=False)
        )
        self.assertEqual(response.text, "Paris.")


class TimeoutEnforcementTests(unittest.TestCase):
    def test_declared_timeout_is_enforced_and_fails_over(self):
        router = _router(
            SlowProvider("slow", ["too late"]),
            ToolCapableCloud("fast", ["on time"]),
        )
        started = time.perf_counter()
        response = router.generate(
            AIRequest("hello", timeout_seconds=0.2, preferred_provider="slow")
        )
        elapsed = time.perf_counter() - started
        self.assertEqual(response.text, "on time")
        self.assertLess(elapsed, 2.5, "router waited for the hung provider")

    def test_timeout_with_no_fallback_reports_failure(self):
        router = _router(SlowProvider("slow", ["too late"]))
        response = router.generate(AIRequest("hello", timeout_seconds=0.2))
        self.assertEqual(response.status, ResultStatus.FAILED)
        self.assertIn("timeout", (response.finish_reason or ""))


class ClassificationTests(unittest.TestCase):
    def test_action_verbs_make_a_request_actionable(self):
        for text in ("open chrome", "delete that file", "send tim an email"):
            self.assertEqual(classify(text).kind, RequestKind.ACTIONABLE, text)
            self.assertTrue(classify(text).requires_tools)

    def test_destructive_wording_is_high_risk(self):
        self.assertEqual(classify("delete that file").risk, RiskLevel.HIGH)
        self.assertEqual(classify("shut down the pc").risk, RiskLevel.HIGH)

    def test_pure_conversation_needs_no_tools(self):
        for text in ("what is the capital of france",
                     "tell me a joke about cats"):
            self.assertFalse(classify(text).is_actionable, text)

    def test_empty_input_is_conversational(self):
        self.assertEqual(classify("").kind, RequestKind.CONVERSATIONAL)



class TurnTimeoutRegressionTests(unittest.TestCase):
    """2026-09-08: a spoken confirmation blew the whole-turn timeout.

    GeminiProvider.generate runs the entire model/tool loop, so the request
    timeout bounds the turn, not the HTTP call. A tool that waits 41.8s for
    the user to say "yes" pushed the turn past the old 60s ceiling; the
    router abandoned its only tool-capable provider and the user heard
    "No AI provider could safely handle that request" for a turn that was
    simply waiting on them.
    """

    def test_default_timeout_survives_a_human_confirmation(self):
        request = AIRequest("delete that file")
        self.assertGreaterEqual(
            request.timeout_seconds, 120,
            "a turn that waits on a spoken yes/no must not be killed",
        )

    def test_a_slow_confirming_turn_completes(self):
        class Confirming(MockProvider):
            capabilities = ProviderCapabilities(
                frozenset({AICapability.TEXT, AICapability.TOOLS}),
                frozenset({ModelTier.FAST}),
                ProviderLocation.CLOUD,
            )

            def generate(self, request):
                time.sleep(0.5)  # stands in for the human answering
                return super().generate(request)

        router = _router(Confirming("gemini", ["Done."]))
        response = router.generate(
            AIRequest("write that file", requires_tools=True, timeout_seconds=5)
        )
        self.assertEqual(response.text, "Done.")

    def test_a_timeout_is_reported_as_a_timeout_not_as_no_provider(self):
        router = _router(SlowProvider("slow", ["late"]))
        response = router.generate(AIRequest("hello", timeout_seconds=0.2))
        self.assertIn("took too long", response.text.lower())
        self.assertNotIn("no ai provider", response.text.lower())

    def test_exclusion_still_reads_as_exclusion(self):
        router = _router(TextOnlyLocal("ollama", ["hi"]))
        response = router.generate(AIRequest("open chrome", requires_tools=True))
        self.assertIn("couldn't find a model", response.text.lower())

if __name__ == "__main__":
    unittest.main()
