"""The strong-model fallback, and the seam that silently lost it.

Log evidence, same machine, same error, two weeks apart:

    2026-08-23  429 on the strong model
                "[gemini_client] Escalation to gemini-3.5-flash failed
                 (429 RESOURCE_EXHAUSTED) -- using the fast model for this
                 turn instead."          -> the user got an answer.

    2026-09-08  429 on the strong model
                "[agent] ... stopped=provider_error:ClientError"
                Jarvis: "I couldn't reach my language model just then."
                ... and again, on the very next turn.

Nothing about the quota changed. What changed is that the tool loop now
catches every provider exception and turns it into a `provider_error`
LoopResult. `_run_turn` returned that result perfectly happily, so
`_ask_strong`'s `except Exception` -- which owns the fallback to the fast
model, the escalation pause, and `_friendly_error`'s quota handling -- had
nothing left to catch. The failure had been converted into a polite string
one layer below the code responsible for recovering from it.

The fix is not to un-catch it in the loop (the loop's job is to always
return a result). It is to make the failure *visible* at the seam:
`TurnResult.provider_failed` tells a caller that owns a fallback that
nothing was generated at all, and carries the provider's own message so the
existing 404 / 429-per-day / 429-per-minute classification still works.
"""

import ast
import pathlib
import unittest

from agent.gateway import AuthorizationDecision, ToolGateway
from agent.ledger import ExecutionLedger
from agent.loop import LoopResult, ModelTurn
from agent.runtime import TurnResult, TurnTrace, handle_request


REPO = pathlib.Path(__file__).resolve().parent.parent


def _gateway():
    return ToolGateway(
        resolver=lambda spec: (lambda **k: "ok"),
        authorizer=lambda spec, args: AuthorizationDecision(True),
        verifier=lambda spec, args, raw: (True, {"verified": True}),
    )


class Failing:
    """A model client that always fails the way the provider did."""

    def __init__(self, error):
        self.error = error
        self.calls = 0

    def send(self, prompt, *, tool_results=(), tools=()):
        self.calls += 1
        raise self.error


# ---------------------------------------------------------------------------
# The seam itself
# ---------------------------------------------------------------------------

class ProviderFailureIsVisibleTests(unittest.TestCase):
    def _result(self, stopped_because, provider_error=""):
        ledger = ExecutionLedger()
        loop = LoopResult(
            text="",
            ledger=ledger,
            stopped_because=stopped_because,
            provider_error=provider_error,
        )
        return TurnResult("...", ledger, TurnTrace(turn_id="t"), loop=loop)

    def test_a_provider_error_is_flagged(self):
        self.assertTrue(self._result("provider_error:ClientError").provider_failed)

    def test_the_providers_own_message_survives(self):
        message = (
            "429 RESOURCE_EXHAUSTED. quota_metric: generate_requests_per_model, "
            "quota_id: GenerateRequestsPerMinutePerProjectPerModel, "
            "quota_value: 5, model: gemini-3.5-flash"
        )
        result = self._result("provider_error:ClientError", message)
        self.assertTrue(result.provider_failed)
        # _ask_strong keys off exactly these substrings to decide between a
        # per-day pause (until midnight) and a per-minute one (two minutes).
        self.assertIn("429", result.provider_error)
        self.assertIn("resource_exhausted", result.provider_error.lower())

    def test_other_stop_reasons_are_not_provider_failures(self):
        for reason in ("model_finished", "max_iterations", "cancelled",
                       "low_confidence_transcript", "empty_transcript"):
            self.assertFalse(self._result(reason).provider_failed, reason)

    def test_a_turn_that_never_reached_the_loop_is_not_a_provider_failure(self):
        # An empty transcript short-circuits before any model call; loop is None.
        bare = TurnResult("Sorry?", ExecutionLedger(), TurnTrace(turn_id="t"))
        self.assertFalse(bare.provider_failed)
        self.assertEqual(bare.provider_error, "")


# ---------------------------------------------------------------------------
# End to end through the runtime
# ---------------------------------------------------------------------------

class EndToEndTests(unittest.TestCase):
    def test_a_429_reaches_the_caller_intact(self):
        error = RuntimeError("429 RESOURCE_EXHAUSTED: quota_value: 5, "
                             "model: gemini-3.5-flash")
        result = handle_request("what should I do about the essay?",
                                Failing(error), tool_gateway=_gateway())
        self.assertTrue(result.provider_failed)
        self.assertIn("429", result.provider_error)

    def test_a_quota_error_is_not_retried(self):
        # Retrying a 429 just burns another request off an exhausted allowance.
        client = Failing(RuntimeError("429 RESOURCE_EXHAUSTED"))
        handle_request("hello there, how are you?", client,
                       tool_gateway=_gateway())
        self.assertEqual(client.calls, 1)

    def test_the_polite_string_is_still_there_for_callers_without_a_fallback(self):
        # main.py has no cheaper model to fall back to, so the text must still
        # be sayable rather than a stack trace.
        result = handle_request("what's the weather?",
                                Failing(RuntimeError("429 RESOURCE_EXHAUSTED")),
                                tool_gateway=_gateway())
        self.assertIn("language model", result.text.lower())

    def test_a_successful_turn_is_not_flagged(self):
        class Fine:
            def send(self, prompt, *, tool_results=(), tools=()):
                return ModelTurn(text="Paris.")

        result = handle_request("what's the capital of France?", Fine(),
                                tool_gateway=_gateway())
        self.assertFalse(result.provider_failed)
        self.assertEqual(result.text, "Paris.")


# ---------------------------------------------------------------------------
# The caller actually uses it
#
# gemini_client can't be imported here (it pulls in pyaudio and a real API
# key), so this reads the source. A structural check is worth having: the
# whole bug was that the two halves compiled and tested fine in isolation.
# ---------------------------------------------------------------------------

class GeminiClientHonoursTheSeamTests(unittest.TestCase):
    def setUp(self):
        source = (REPO / "gemini_client.py").read_text(encoding="utf-8")
        self.tree = ast.parse(source)
        self.functions = {
            node.name: node
            for node in ast.walk(self.tree)
            if isinstance(node, ast.FunctionDef)
        }

    def test_run_turn_raises_when_the_provider_failed(self):
        run_turn = self.functions.get("_run_turn")
        self.assertIsNotNone(run_turn, "_run_turn should exist in gemini_client")

        guarded = [
            node for node in ast.walk(run_turn)
            if isinstance(node, ast.If)
            and any(
                isinstance(sub, ast.Attribute) and sub.attr == "provider_failed"
                for sub in ast.walk(node.test)
            )
            and any(isinstance(sub, ast.Raise) for sub in ast.walk(node))
        ]
        self.assertTrue(
            guarded,
            "_run_turn must re-raise on result.provider_failed, or _ask_strong's "
            "fallback to the fast model can never fire (2026-09-08 regression).",
        )

    def test_the_error_type_exists_and_is_an_exception(self):
        names = {
            node.name for node in ast.walk(self.tree)
            if isinstance(node, ast.ClassDef)
        }
        self.assertIn("ProviderTurnError", names)

    def test_ask_strong_still_falls_back_to_the_fast_model(self):
        ask_strong = self.functions.get("_ask_strong")
        self.assertIsNotNone(ask_strong)
        handlers = [
            node for node in ast.walk(ask_strong)
            if isinstance(node, ast.ExceptHandler)
        ]
        self.assertTrue(handlers, "_ask_strong must handle a failed escalation")
        calls_fast = any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_ask_fast"
            for handler in handlers
            for node in ast.walk(handler)
        )
        self.assertTrue(
            calls_fast,
            "the escalation handler must fall back to the fast model",
        )


if __name__ == "__main__":
    unittest.main()
