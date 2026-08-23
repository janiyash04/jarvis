"""The model proposes; the runtime disposes.

These tests drive the loop with a scripted fake model, so they cover the
awkward provider behaviours (function-call parts with no text, repeated
calls, malformed arguments) without needing Gemini, Ollama or a network.
"""

import threading
import unittest

from agent.gateway import AuthorizationDecision, ToolGateway
from agent.ledger import ActionState, ExecutionLedger
from agent.loop import ModelTurn, ToolCall, run_tool_loop


class ScriptedModel:
    """Replays a fixed list of turns and records what it was told."""

    def __init__(self, turns):
        self._turns = list(turns)
        self.received: list[tuple] = []
        self.calls = 0

    def send(self, prompt, *, tool_results=(), tools=()):
        self.calls += 1
        self.received.append(tuple(tool_results))
        if not self._turns:
            return ModelTurn(text="(nothing further)")
        return self._turns.pop(0)


def _gateway(function=lambda **k: "ok", verifier=None, authorizer=None):
    return ToolGateway(
        resolver=lambda spec: function,
        authorizer=authorizer or (lambda spec, args: AuthorizationDecision(True)),
        verifier=verifier or (lambda spec, args, raw: (True, {"verified": True})),
    )


class BasicLoopTests(unittest.TestCase):
    def test_plain_answer_runs_no_tools(self):
        model = ScriptedModel([ModelTurn(text="Paris.")])
        result = run_tool_loop("capital of France?", model, tool_gateway=_gateway())
        self.assertEqual(result.text, "Paris.")
        self.assertFalse(result.used_tools)
        self.assertEqual(len(result.ledger), 0)

    def test_tool_call_then_answer(self):
        model = ScriptedModel([
            ModelTurn(tool_calls=(ToolCall("app.open", {"app_name": "Chrome"}),)),
            ModelTurn(text="Chrome is up."),
        ])
        result = run_tool_loop("open chrome", model, tool_gateway=_gateway())
        self.assertEqual(result.text, "Chrome is up.")
        self.assertEqual(len(result.ledger), 1)
        self.assertEqual(result.ledger.records()[0].state, ActionState.VERIFIED)

    def test_tool_results_are_reported_back_to_the_model(self):
        model = ScriptedModel([
            ModelTurn(tool_calls=(ToolCall("app.open", {"app_name": "Chrome"}),)),
            ModelTurn(text="done"),
        ])
        run_tool_loop("open chrome", model, tool_gateway=_gateway())
        second_call_inputs = model.received[1]
        self.assertEqual(len(second_call_inputs), 1)
        payload = second_call_inputs[0].as_model_payload()
        self.assertEqual(payload["tool"], "app.open")
        self.assertTrue(payload["verified"])

    def test_model_is_told_when_a_result_was_not_verified(self):
        model = ScriptedModel([
            ModelTurn(tool_calls=(ToolCall("app.open", {"app_name": "Chrome"}),)),
            ModelTurn(text="done"),
        ])
        run_tool_loop(
            "open chrome", model,
            tool_gateway=_gateway(verifier=lambda s, a, r: (False, {})),
        )
        payload = model.received[1][0].as_model_payload()
        self.assertFalse(payload["verified"])
        self.assertEqual(payload["state"], "succeeded_unverified")

    def test_multiple_tool_calls_in_one_turn_all_execute(self):
        model = ScriptedModel([
            ModelTurn(tool_calls=(
                ToolCall("app.open", {"app_name": "Chrome"}),
                ToolCall("camera.open", {}),
            )),
            ModelTurn(text="both done"),
        ])
        result = run_tool_loop("open chrome and camera", model,
                               tool_gateway=_gateway())
        self.assertEqual(len(result.ledger), 2)


class MalformedAndAbusiveCallTests(unittest.TestCase):
    def test_unknown_tool_is_reported_not_executed(self):
        model = ScriptedModel([
            ModelTurn(tool_calls=(ToolCall("os.rm_rf", {"path": "/"}),)),
            ModelTurn(text="couldn't do that"),
        ])
        result = run_tool_loop("wipe disk", model, tool_gateway=_gateway())
        record = result.ledger.records()[0]
        self.assertEqual(record.error_code, "UNKNOWN_TOOL")
        self.assertFalse(record.proves_completion)

    def test_malformed_arguments_do_not_reach_the_tool(self):
        seen = []
        model = ScriptedModel([
            ModelTurn(tool_calls=(ToolCall("app.open", {}),)),
            ModelTurn(text="need a name"),
        ])
        result = run_tool_loop(
            "open", model,
            tool_gateway=_gateway(function=lambda **k: seen.append(k) or "ok"),
        )
        self.assertEqual(seen, [])
        self.assertEqual(result.ledger.records()[0].error_code,
                         "INVALID_ARGUMENTS")

    def test_repeated_identical_calls_are_refused(self):
        call = ToolCall("app.open", {"app_name": "Chrome"})
        model = ScriptedModel([
            ModelTurn(tool_calls=(call,)),
            ModelTurn(tool_calls=(call,)),
            ModelTurn(tool_calls=(call,)),
            ModelTurn(text="stuck"),
        ])
        result = run_tool_loop("open chrome", model, tool_gateway=_gateway(),
                               max_repeats=2)
        refusals = [o for o in result.outcomes if o.error_code == "REPEATED_CALL"]
        self.assertTrue(refusals)

    def test_non_idempotent_side_effect_is_not_repeated(self):
        call = ToolCall("email.compose", {"to": "tim", "subject": "hi",
                                          "body": "hello"})
        model = ScriptedModel([
            ModelTurn(tool_calls=(call,)),
            ModelTurn(tool_calls=(call,)),
            ModelTurn(text="sent"),
        ])
        result = run_tool_loop("email tim", model, tool_gateway=_gateway())
        refusals = [
            o for o in result.outcomes
            if o.error_code == "NON_IDEMPOTENT_REPEAT"
        ]
        self.assertEqual(len(refusals), 1, "a second send must be refused")

    def test_runaway_loop_is_bounded(self):
        endless = ModelTurn(tool_calls=(ToolCall("system.diagnostics", {}),))

        class Endless:
            def send(self, prompt, *, tool_results=(), tools=()):
                return endless

        result = run_tool_loop("spin", Endless(), tool_gateway=_gateway(),
                               max_iterations=3, max_repeats=99)
        self.assertEqual(result.stopped_because, "max_iterations")
        self.assertEqual(result.iterations, 3)


class ProviderEdgeCaseTests(unittest.TestCase):
    def test_response_with_no_text_returns_empty_not_a_fake_answer(self):
        # Mirrors the real log line: "there are non-text parts in the
        # response ... returning concatenated text result from text parts".
        model = ScriptedModel([ModelTurn(text="")])
        result = run_tool_loop("do something", model, tool_gateway=_gateway())
        self.assertEqual(result.text, "")
        self.assertEqual(result.stopped_because, "model_finished")

    def test_provider_exception_is_contained(self):
        class Broken:
            def send(self, prompt, *, tool_results=(), tools=()):
                raise ConnectionError("network down")

        result = run_tool_loop("hi", Broken(), tool_gateway=_gateway())
        self.assertTrue(result.stopped_because.startswith("provider_error"))
        self.assertEqual(result.text, "")

    def test_cancellation_stops_the_loop(self):
        cancel = threading.Event()
        cancel.set()
        model = ScriptedModel([ModelTurn(text="should not be reached")])
        result = run_tool_loop("hi", model, tool_gateway=_gateway(),
                               cancel_event=cancel)
        self.assertEqual(result.stopped_because, "cancelled")
        self.assertEqual(model.calls, 0)

    def test_denied_tool_is_surfaced_to_the_model(self):
        model = ScriptedModel([
            ModelTurn(tool_calls=(ToolCall("file.delete", {"path": "/x"}),)),
            ModelTurn(text="I wasn't allowed."),
        ])
        gw = _gateway(
            authorizer=lambda spec, args: AuthorizationDecision(
                False, "confirmation missing", "CONFIRMATION_REQUIRED"
            )
        )
        result = run_tool_loop("delete x", model, tool_gateway=gw)
        self.assertEqual(result.ledger.records()[0].state, ActionState.DENIED)
        self.assertEqual(model.received[1][0].state, ActionState.DENIED)


if __name__ == "__main__":
    unittest.main()
