"""End-to-end pipeline behaviour, with no real model or hardware.

This is where the individual guarantees are checked as a whole: a mishear
never acts, a failed tool never becomes "done", and a text-only fallback
cannot pretend it has hands.
"""

import unittest

from agent.gateway import AuthorizationDecision, ToolGateway
from agent.ledger import ActionState
from agent.loop import ModelTurn, ToolCall
from agent.runtime import handle_request


class ScriptedModel:
    def __init__(self, turns):
        self._turns = list(turns)
        self.prompts = []

    def send(self, prompt, *, tool_results=(), tools=()):
        self.prompts.append(prompt)
        if not self._turns:
            return ModelTurn(text="(done)")
        return self._turns.pop(0)


def _gateway(function=lambda **k: "ok", verified=True, allowed=True):
    return ToolGateway(
        resolver=lambda spec: function,
        authorizer=lambda spec, args: AuthorizationDecision(
            allowed, "" if allowed else "denied"
        ),
        verifier=lambda spec, args, raw: (True, {"verified": verified}),
    )


class TranscriptGateTests(unittest.TestCase):
    def test_garbled_transcript_asks_for_a_repeat_and_runs_nothing(self):
        # The exact shape of the real-world failure from jarvis.log.
        model = ScriptedModel([
            ModelTurn(tool_calls=(ToolCall("url.open", {"url": "https://x"}),))
        ])
        result = handle_request(
            "ganado taxi from fairfield ohio", model, tool_gateway=_gateway()
        )
        self.assertIn("didn't catch that", result.text)
        self.assertEqual(len(result.ledger), 0)
        self.assertEqual(model.prompts, [], "model must not be consulted")
        self.assertEqual(result.trace.stopped_because,
                         "low_confidence_transcript")

    def test_ordinary_short_commands_still_work(self):
        for command in ("open chrome", "what time is it", "stop",
                        "play some music", "check my email"):
            model = ScriptedModel([ModelTurn(text="fine")])
            result = handle_request(command, model, tool_gateway=_gateway())
            self.assertNotIn("didn't catch that", result.text, command)

    def test_empty_input_is_handled(self):
        result = handle_request("   ", ScriptedModel([]), tool_gateway=_gateway())
        self.assertEqual(result.trace.stopped_because, "empty_transcript")


class GroundedResponseTests(unittest.TestCase):
    def test_verified_action_keeps_the_models_wording(self):
        model = ScriptedModel([
            ModelTurn(tool_calls=(ToolCall("app.open", {"app_name": "Chrome"}),)),
            ModelTurn(text="I've opened Chrome."),
        ])
        result = handle_request("open chrome", model, tool_gateway=_gateway())
        self.assertEqual(result.text, "I've opened Chrome.")
        self.assertFalse(result.modified_by_guard)

    def test_failed_action_cannot_be_reported_as_success(self):
        model = ScriptedModel([
            ModelTurn(tool_calls=(ToolCall("app.open", {"app_name": "Chrome"}),)),
            ModelTurn(text="I've opened Chrome."),
        ])
        gw = _gateway(function=lambda **k: {"status": "failed",
                                            "message": "not installed"})
        result = handle_request("open chrome", model, tool_gateway=gw)
        self.assertTrue(result.modified_by_guard)
        self.assertNotIn("I've opened Chrome", result.text)
        self.assertEqual(result.ledger.records()[0].state, ActionState.FAILED)

    def test_unverified_action_is_downgraded(self):
        model = ScriptedModel([
            ModelTurn(tool_calls=(ToolCall("app.open", {"app_name": "Chrome"}),)),
            ModelTurn(text="Done, sir."),
        ])
        gw = ToolGateway(
            resolver=lambda spec: (lambda **k: "ok"),
            authorizer=lambda spec, args: AuthorizationDecision(True),
            verifier=lambda spec, args, raw: (False, {}),
        )
        result = handle_request("open chrome", model, tool_gateway=gw)
        self.assertTrue(result.modified_by_guard)
        self.assertIn("couldn't confirm", result.text)

    def test_claim_with_no_tool_call_at_all_is_rewritten(self):
        model = ScriptedModel([ModelTurn(text="Done — I've sent that email.")])
        result = handle_request("email tim", model, tool_gateway=_gateway())
        self.assertTrue(result.modified_by_guard)
        self.assertNotIn("sent that email", result.text)

    def test_empty_model_text_is_rendered_from_the_ledger(self):
        # Provider returned only function-call parts: no prose to speak.
        model = ScriptedModel([
            ModelTurn(tool_calls=(ToolCall("app.open", {"app_name": "Chrome"}),)),
            ModelTurn(text=""),
        ])
        result = handle_request("open chrome", model, tool_gateway=_gateway())
        self.assertTrue(result.text)
        self.assertIn("app open", result.text.lower())

    def test_denied_action_is_reported_honestly(self):
        model = ScriptedModel([
            ModelTurn(tool_calls=(ToolCall("file.delete", {"path": "/x"}),)),
            ModelTurn(text="Deleted it."),
        ])
        result = handle_request("delete x", model,
                                tool_gateway=_gateway(allowed=False))
        self.assertTrue(result.modified_by_guard)
        self.assertIn("permitted", result.text.lower())


class ReadOnlyTurnTests(unittest.TestCase):
    def test_text_only_fallback_cannot_perform_actions(self):
        model = ScriptedModel([
            ModelTurn(tool_calls=(ToolCall("app.open", {"app_name": "Chrome"}),)),
            ModelTurn(text="I've opened Chrome."),
        ])
        result = handle_request(
            "open chrome", model, tool_gateway=_gateway(), allow_actions=False
        )
        self.assertEqual(result.ledger.records()[0].state, ActionState.DENIED)
        self.assertNotIn("I've opened Chrome", result.text)

    def test_read_only_turn_still_allows_queries(self):
        model = ScriptedModel([
            ModelTurn(tool_calls=(ToolCall("datetime.current", {}),)),
            ModelTurn(text="It's three o'clock."),
        ])
        result = handle_request(
            "what time is it", model, tool_gateway=_gateway(),
            allow_actions=False,
        )
        self.assertNotEqual(result.ledger.records()[0].state, ActionState.DENIED)


class TraceTests(unittest.TestCase):
    def test_trace_records_decisions_without_leaking_content(self):
        captured = []
        model = ScriptedModel([
            ModelTurn(tool_calls=(ToolCall("app.open", {"app_name": "Chrome"}),)),
            ModelTurn(text="Done, sir."),
        ])
        gw = ToolGateway(
            resolver=lambda spec: (lambda **k: "ok"),
            authorizer=lambda spec, args: AuthorizationDecision(True),
            verifier=lambda spec, args, raw: (False, {}),
        )
        handle_request("open chrome", model, tool_gateway=gw,
                       trace_sink=captured.append)
        self.assertEqual(len(captured), 1)
        payload = captured[0].as_dict()
        self.assertTrue(payload["acted"])
        self.assertTrue(payload["guard_modified"])
        self.assertEqual(payload["transcript_confidence"], "ok")

    def test_trace_sink_failure_never_breaks_the_turn(self):
        def broken(trace):
            raise RuntimeError("sink down")

        model = ScriptedModel([ModelTurn(text="fine")])
        result = handle_request("hello there", model, tool_gateway=_gateway(),
                                trace_sink=broken)
        self.assertEqual(result.text, "fine")


class ConversationLoggingTests(unittest.TestCase):
    def test_the_guarded_text_is_what_gets_logged(self):
        logged = []
        model = ScriptedModel([ModelTurn(text="Done, sir.")])
        result = handle_request(
            "open chrome", model, tool_gateway=_gateway(),
            conversation_logger=lambda role, text: logged.append((role, text)),
        )
        self.assertEqual(logged[-1][0], "model")
        self.assertEqual(logged[-1][1], result.text)
        self.assertNotIn("Done, sir.", logged[-1][1])


if __name__ == "__main__":
    unittest.main()
