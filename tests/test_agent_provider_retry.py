"""The transient-provider retry, and the regression that killed it.

On 2026-09-08 two turns died outright on a Gemini 503:

    HTTP/1.1 503 Service Unavailable
    [agent] ... stopped=provider_error:ServerError
    Jarvis: "I couldn't reach my language model just then."

gemini_client still had its retry-once-on-503 logic, but it could never fire:
the tool loop catches every provider exception and converts it into a
`provider_error` LoopResult rather than re-raising, so the outer `except` was
orphaned by the refactor that introduced the loop. The retry now lives inside
the loop, where the failure actually happens.
"""

import unittest

from agent.gateway import AuthorizationDecision, ToolGateway
from agent.loop import (
    ModelTurn,
    ToolCall,
    is_transient_provider_error,
    run_tool_loop,
)


def _gateway():
    return ToolGateway(
        resolver=lambda spec: (lambda **k: "ok"),
        authorizer=lambda spec, args: AuthorizationDecision(True),
        verifier=lambda spec, args, raw: (True, {"verified": True}),
    )


class Flaky:
    """Fails with `error` for the first `fail_times` calls, then succeeds."""

    def __init__(self, error, fail_times=1, reply="recovered"):
        self.error = error
        self.fail_times = fail_times
        self.reply = reply
        self.calls = 0

    def send(self, prompt, *, tool_results=(), tools=()):
        self.calls += 1
        if self.calls <= self.fail_times:
            raise self.error
        return ModelTurn(text=self.reply)


class TransientClassificationTests(unittest.TestCase):
    def test_server_errors_are_transient(self):
        for message in (
            "503 Service Unavailable",
            "500 Internal Server Error",
            "The model is overloaded. Please try again later.",
            "Deadline exceeded",
            "connection reset by peer",
        ):
            self.assertTrue(
                is_transient_provider_error(RuntimeError(message)), message
            )

    def test_quota_and_auth_failures_are_not_retried(self):
        # Retrying these burns another request off an exhausted daily
        # allowance, or re-sends a request that will never be accepted.
        for message in (
            "429 RESOURCE_EXHAUSTED: quota exceeded",
            "401 API_KEY_INVALID",
            "403 permission denied",
            "404 model not_found",
        ):
            self.assertFalse(
                is_transient_provider_error(RuntimeError(message)), message
            )

    def test_unknown_errors_are_not_retried(self):
        self.assertFalse(is_transient_provider_error(ValueError("weird")))


class RetryBehaviourTests(unittest.TestCase):
    def test_a_503_is_retried_and_the_turn_succeeds(self):
        slept = []
        client = Flaky(RuntimeError("503 Service Unavailable"))
        result = run_tool_loop(
            "hello", client, tool_gateway=_gateway(),
            sleeper=slept.append,
        )
        self.assertEqual(result.text, "recovered")
        self.assertEqual(client.calls, 2)
        self.assertEqual(result.stopped_because, "model_finished")
        self.assertTrue(slept, "a backoff pause should have happened")

    def test_backoff_has_jitter_and_is_bounded(self):
        slept = []
        client = Flaky(RuntimeError("503"), fail_times=1)
        run_tool_loop("hi", client, tool_gateway=_gateway(),
                      sleeper=slept.append)
        self.assertEqual(len(slept), 1)
        self.assertGreater(slept[0], 0)
        self.assertLess(slept[0], 5)

    def test_a_quota_error_is_not_retried(self):
        client = Flaky(RuntimeError("429 RESOURCE_EXHAUSTED quota"))
        result = run_tool_loop("hello", client, tool_gateway=_gateway(),
                               sleeper=lambda s: None)
        self.assertEqual(client.calls, 1, "quota errors must not be retried")
        self.assertTrue(result.stopped_because.startswith("provider_error"))

    def test_persistent_failure_gives_up_and_reports_honestly(self):
        client = Flaky(RuntimeError("503"), fail_times=99)
        result = run_tool_loop("hello", client, tool_gateway=_gateway(),
                               sleeper=lambda s: None)
        self.assertTrue(result.stopped_because.startswith("provider_error"))
        self.assertEqual(result.text, "")
        self.assertIn("503", result.provider_error)

    def test_retry_count_is_configurable(self):
        client = Flaky(RuntimeError("503"), fail_times=2)
        result = run_tool_loop("hello", client, tool_gateway=_gateway(),
                               provider_attempts=3, sleeper=lambda s: None)
        self.assertEqual(client.calls, 3)
        self.assertEqual(result.text, "recovered")

    def test_a_failure_mid_conversation_is_also_retried(self):
        """The 503 can land on the second call, after a tool has already run."""

        class LateFlaky:
            def __init__(self):
                self.calls = 0

            def send(self, prompt, *, tool_results=(), tools=()):
                self.calls += 1
                if self.calls == 1:
                    return ModelTurn(tool_calls=(
                        ToolCall("app.open", {"app_name": "Chrome"}),
                    ))
                if self.calls == 2:
                    raise RuntimeError("503 Service Unavailable")
                return ModelTurn(text="Chrome is open.")

        client = LateFlaky()
        result = run_tool_loop("open chrome", client, tool_gateway=_gateway(),
                               sleeper=lambda s: None)
        self.assertEqual(result.text, "Chrome is open.")
        self.assertEqual(len(result.ledger), 1,
                         "the tool must not be re-executed by a provider retry")

    def test_provider_retry_never_re_executes_a_tool(self):
        """The retry is for generation only; side effects are not repeated."""
        executions = []

        gw = ToolGateway(
            resolver=lambda spec: (lambda **k: executions.append(k) or "sent"),
            authorizer=lambda spec, args: AuthorizationDecision(True),
            verifier=lambda spec, args, raw: (True, {"verified": True}),
        )

        class SendThenFail:
            def __init__(self):
                self.calls = 0

            def send(self, prompt, *, tool_results=(), tools=()):
                self.calls += 1
                if self.calls == 1:
                    return ModelTurn(tool_calls=(
                        ToolCall("email.compose",
                                 {"to": "tim", "subject": "x", "body": "y"}),
                    ))
                if self.calls == 2:
                    raise RuntimeError("503")
                return ModelTurn(text="Sent.")

        run_tool_loop("email tim", SendThenFail(), tool_gateway=gw,
                      sleeper=lambda s: None)
        self.assertEqual(len(executions), 1,
                         "a provider retry must not re-send the email")


class ProductionShapeTests(unittest.TestCase):
    def test_the_logged_failure_now_recovers(self):
        """Replays 2026-09-08 task_3d4 / task_5e2."""
        client = Flaky(
            RuntimeError(
                "ServerError: 503 UNAVAILABLE. The service is currently "
                "unavailable."
            ),
            reply="Here's what's on your screen.",
        )
        result = run_tool_loop("let me see my screen", client,
                               tool_gateway=_gateway(), sleeper=lambda s: None)
        self.assertNotIn("provider_error", result.stopped_because)
        self.assertEqual(result.text, "Here's what's on your screen.")


if __name__ == "__main__":
    unittest.main()
