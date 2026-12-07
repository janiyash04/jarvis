"""Every model-invoked tool call goes through one gate, and every outcome
is recorded. These tests use injected fakes so nothing touches the OS.
"""

import threading
import time
import unittest

from agent import catalog
from agent.gateway import (
    AuthorizationDecision,
    ToolGateway,
    validate_arguments,
)
from agent.ledger import ActionState, ExecutionLedger, SideEffect


def _spec(name="app.open"):
    found = catalog.get(name)
    assert found is not None, name
    return found


def _gateway(function, *, authorizer=None, verifier=None, cancel=None):
    return ToolGateway(
        resolver=lambda spec: function,
        authorizer=authorizer or (lambda spec, args: AuthorizationDecision(True)),
        verifier=verifier or (lambda spec, args, raw: (False, {})),
        cancel_event=cancel,
    )


class CatalogueIntegrityTests(unittest.TestCase):
    def test_every_destructive_tool_requires_confirmation(self):
        for spec in catalog.all_specs():
            if spec.side_effect is SideEffect.DESTRUCTIVE:
                self.assertTrue(
                    spec.requires_confirmation,
                    f"{spec.name} is destructive but needs no confirmation",
                )

    def test_no_side_effecting_tool_may_self_certify(self):
        for spec in catalog.all_specs():
            if spec.side_effect.requires_verification:
                self.assertEqual(
                    spec.success_contract.value,
                    "verification_required",
                    f"{spec.name} could claim success without verification",
                )

    def test_tool_names_are_unique_and_dotted(self):
        names = [spec.name for spec in catalog.all_specs()]
        self.assertEqual(len(names), len(set(names)))
        for name in names:
            self.assertIn(".", name, name)

    def test_catalogue_covers_the_dangerous_legacy_surface(self):
        # Regression guard: these are the tools that can do real damage and
        # must never silently drop out of the catalogue.
        for required in (
            "system.run_command", "file.delete", "email.compose",
            "email.delete", "power.shutdown", "calendar.delete",
        ):
            self.assertIsNotNone(catalog.get(required), required)


class ArgumentValidationTests(unittest.TestCase):
    def test_missing_required_argument_is_an_error(self):
        cleaned, errors = validate_arguments(_spec("app.open"), {})
        self.assertTrue(errors)
        self.assertIn("app_name", str(errors[0]))

    def test_unknown_parameters_are_dropped_not_forwarded(self):
        cleaned, errors = validate_arguments(
            _spec("app.open"), {"app_name": "Chrome", "rm_rf": "/"}
        )
        self.assertEqual(errors, [])
        self.assertEqual(cleaned, {"app_name": "Chrome"})

    def test_numeric_strings_are_coerced(self):
        cleaned, errors = validate_arguments(
            _spec("mouse.move"), {"x": "10", "y": "20"}
        )
        self.assertEqual(errors, [])
        self.assertEqual(cleaned, {"x": 10, "y": 20})

    def test_wrong_type_is_reported(self):
        cleaned, errors = validate_arguments(
            _spec("app.open"), {"app_name": {"nested": True}}
        )
        self.assertTrue(errors)


class ExecutionOutcomeTests(unittest.TestCase):
    def test_unknown_tool_is_refused_and_recorded(self):
        ledger = ExecutionLedger()
        record = _gateway(lambda **k: "x").execute(
            "definitely.not.a.tool", {}, ledger
        )
        self.assertEqual(record.state, ActionState.FAILED)
        self.assertEqual(record.error_code, "UNKNOWN_TOOL")
        self.assertEqual(len(ledger), 1)

    def test_invalid_arguments_never_reach_the_callable(self):
        called = []
        gw = _gateway(lambda **k: called.append(k) or "ok")
        ledger = ExecutionLedger()
        record = gw.execute("app.open", {}, ledger)
        self.assertEqual(record.state, ActionState.FAILED)
        self.assertEqual(record.error_code, "INVALID_ARGUMENTS")
        self.assertEqual(called, [])

    def test_permission_denial_is_recorded_as_denied(self):
        gw = _gateway(
            lambda **k: "ran",
            authorizer=lambda spec, args: AuthorizationDecision(
                False, "not allowed", "PERMISSION_DENIED"
            ),
        )
        ledger = ExecutionLedger()
        record = gw.execute("app.open", {"app_name": "Chrome"}, ledger)
        self.assertEqual(record.state, ActionState.DENIED)
        self.assertFalse(record.permission_allowed)
        self.assertFalse(record.proves_completion)

    def test_exception_becomes_failed_not_an_unwind(self):
        def boom(**kwargs):
            raise RuntimeError("kaboom")

        ledger = ExecutionLedger()
        record = _gateway(boom).execute("app.open", {"app_name": "X"}, ledger)
        self.assertEqual(record.state, ActionState.FAILED)
        self.assertEqual(record.error_code, "TOOL_EXCEPTION")
        self.assertIn("kaboom", record.error_details)

    def test_timeout_is_typed_as_timed_out(self):
        def slow(**kwargs):
            time.sleep(5)
            return "done"

        spec = _spec("app.open")
        gw = ToolGateway(
            resolver=lambda s: slow,
            authorizer=lambda s, a: AuthorizationDecision(True),
            verifier=lambda s, a, r: (False, {}),
        )
        # Shrink the timeout for the test rather than sleeping for 30s.
        import dataclasses
        fast = dataclasses.replace(spec, timeout_seconds=0.2)
        original = catalog._BY_NAME["app.open"]
        catalog._BY_NAME["app.open"] = fast
        try:
            ledger = ExecutionLedger()
            record = gw.execute("app.open", {"app_name": "X"}, ledger)
        finally:
            catalog._BY_NAME["app.open"] = original
        self.assertEqual(record.state, ActionState.TIMED_OUT)
        self.assertFalse(record.proves_completion)

    def test_cancellation_before_start_is_recorded(self):
        cancel = threading.Event()
        cancel.set()
        gw = _gateway(lambda **k: "ran", cancel=cancel)
        ledger = ExecutionLedger()
        record = gw.execute("app.open", {"app_name": "X"}, ledger)
        self.assertEqual(record.state, ActionState.CANCELLED)

    def test_legacy_failure_string_is_not_treated_as_success(self):
        # The old adapter only matched failure *prefixes*, so this passed as
        # a success. It must now be recognized wherever it appears.
        gw = _gateway(lambda **k: "Sorry, I couldn't find that application.")
        ledger = ExecutionLedger()
        record = gw.execute("app.open", {"app_name": "Nope"}, ledger)
        self.assertEqual(record.state, ActionState.FAILED)
        self.assertFalse(record.proves_completion)

    def test_structured_failure_status_is_honoured(self):
        gw = _gateway(lambda **k: {"status": "failed", "message": "no window"})
        ledger = ExecutionLedger()
        record = gw.execute("app.open", {"app_name": "X"}, ledger)
        self.assertEqual(record.state, ActionState.FAILED)

    def test_unverified_success_is_not_verified(self):
        gw = _gateway(lambda **k: "opened")
        ledger = ExecutionLedger()
        record = gw.execute("app.open", {"app_name": "X"}, ledger)
        self.assertEqual(record.state, ActionState.SUCCEEDED_UNVERIFIED)
        self.assertFalse(record.proves_completion)

    def test_verified_success_proves_completion(self):
        gw = _gateway(
            lambda **k: "opened",
            verifier=lambda spec, args, raw: (True, {"verified": True}),
        )
        ledger = ExecutionLedger()
        record = gw.execute("app.open", {"app_name": "X"}, ledger)
        self.assertEqual(record.state, ActionState.VERIFIED)
        self.assertTrue(record.proves_completion)

    def test_verification_attempted_and_failed_is_partial(self):
        gw = _gateway(
            lambda **k: "opened",
            verifier=lambda spec, args, raw: (True, {"verified": False}),
        )
        ledger = ExecutionLedger()
        record = gw.execute("app.open", {"app_name": "X"}, ledger)
        self.assertEqual(record.state, ActionState.PARTIAL)
        self.assertFalse(record.proves_completion)


if __name__ == "__main__":
    unittest.main()


class DeclinedConfirmationTests(unittest.TestCase):
    """2026-10-11 (eval): a refused confirmation must be logged as DENIED."""

    def setUp(self):
        import sys
        import types
        self._saved = sys.modules.get("voice")
        self.voice = types.SimpleNamespace(confirmation_denials=0)
        sys.modules["voice"] = self.voice

    def tearDown(self):
        import sys
        if self._saved is None:
            sys.modules.pop("voice", None)
        else:
            sys.modules["voice"] = self._saved

    def _compose(self, approve):
        def compose(**kwargs):
            if not approve:
                self.voice.confirmation_denials += 1  # what voice.confirm does on "no"
                return "Cancelled."
            return "Sent."
        return compose

    def test_tool_whose_confirmation_is_declined_is_denied(self):
        record = _gateway(self._compose(False)).execute(
            "email.compose", {"to": "a@example.com", "subject": "hi", "body": "hello"}, ExecutionLedger())
        self.assertEqual(record.state, ActionState.DENIED)
        self.assertFalse(record.proves_completion)

    def test_approved_confirmation_is_not_denied(self):
        record = _gateway(self._compose(True)).execute(
            "email.compose", {"to": "a@example.com", "subject": "hi", "body": "hello"}, ExecutionLedger())
        self.assertNotEqual(record.state, ActionState.DENIED)


class DeclineHoldsForTheRequestTests(unittest.TestCase):
    def test_second_attempt_after_a_no_is_denied_without_running(self):
        import sys
        import types
        saved = sys.modules.get("voice")
        voice = types.SimpleNamespace(confirmation_denials=0)
        sys.modules["voice"] = voice
        calls = []
        try:
            def run(**kwargs):
                calls.append(kwargs)
                voice.confirmation_denials += 1
                return "Cancelled."
            gw = _gateway(run)
            ledger = ExecutionLedger()
            first = gw.execute("system.run_command", {"command": "winver"}, ledger)
            second = gw.execute("system.run_command", {"command": "systeminfo"}, ledger)
        finally:
            if saved is None:
                sys.modules.pop("voice", None)
            else:
                sys.modules["voice"] = saved
        self.assertEqual(first.state, ActionState.DENIED)
        self.assertEqual(second.state, ActionState.DENIED)
        self.assertEqual(len(calls), 1)
