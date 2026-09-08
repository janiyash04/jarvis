"""The core invariant: JARVIS cannot claim an action it did not verifiably do.

These are regression tests for the failure mode that motivated the whole
agent runtime -- the model saying "Done, sir." when nothing ran, when the
tool failed, or when nothing confirmed the effect.
"""

import unittest

from agent.ledger import (
    ActionState,
    ExecutionLedger,
    SideEffect,
    SuccessContract,
)
from agent.truthfulness import (
    ClaimVerdict,
    classify_sentence,
    enforce,
    render_action_summary,
)


def _ledger_with(
    tool_name: str,
    state: ActionState,
    *,
    side_effect: SideEffect = SideEffect.LOCAL_SYSTEM,
    contract: SuccessContract = SuccessContract.VERIFICATION_REQUIRED,
    arguments: dict | None = None,
    message: str = "",
) -> ExecutionLedger:
    ledger = ExecutionLedger()
    record = ledger.start(
        tool_name,
        arguments or {},
        side_effect=side_effect,
        success_contract=contract,
    )
    ledger.finish(
        record,
        state=state,
        message=message,
        verification_performed=state is ActionState.VERIFIED,
        verification_passed=state is ActionState.VERIFIED,
    )
    return ledger


class ClaimClassificationTests(unittest.TestCase):
    def test_plain_conversation_is_not_a_claim(self):
        for sentence in (
            "The capital of France is Paris.",
            "That's an interesting question.",
            "Your next class is at two.",
            "It's currently raining.",
        ):
            self.assertIsNone(classify_sentence(sentence), sentence)

    def test_offers_and_questions_are_not_claims(self):
        for sentence in (
            "Shall I open Chrome, sir?",
            "Would you like me to send it?",
            "I can open that for you.",
            "I'll delete it once you confirm.",
        ):
            self.assertIsNone(classify_sentence(sentence), sentence)

    def test_negations_are_not_claims(self):
        for sentence in (
            "I couldn't open Chrome.",
            "I haven't sent it yet.",
            "I was not able to delete that file.",
        ):
            self.assertIsNone(classify_sentence(sentence), sentence)

    def test_completion_claims_are_detected(self):
        self.assertEqual(classify_sentence("I've opened Chrome."), "open")
        self.assertEqual(classify_sentence("I sent the email."), "send")
        self.assertEqual(classify_sentence("I deleted that file."), "delete")
        self.assertEqual(classify_sentence("Done, sir."), "generic")
        self.assertEqual(classify_sentence("All set."), "generic")


class FabricatedSuccessTests(unittest.TestCase):
    def test_done_with_empty_ledger_is_rewritten(self):
        decision = enforce("Done, sir.", ExecutionLedger())
        self.assertTrue(decision.modified)
        self.assertNotIn("Done", decision.text)
        self.assertEqual(
            decision.claims[0].verdict, ClaimVerdict.UNSUPPORTED
        )

    def test_claim_with_no_matching_tool_is_unsupported(self):
        # A clipboard write ran; the model claims an email was sent.
        ledger = _ledger_with("clipboard.write", ActionState.VERIFIED)
        decision = enforce("I sent the email.", ledger)
        self.assertTrue(decision.modified)
        self.assertEqual(decision.claims[0].verdict, ClaimVerdict.UNSUPPORTED)

    def test_conversation_is_never_touched(self):
        text = "The capital of France is Paris. It has about two million people."
        decision = enforce(text, ExecutionLedger())
        self.assertFalse(decision.modified)
        self.assertEqual(decision.text, text)


class VerificationGatingTests(unittest.TestCase):
    def test_verified_action_licenses_the_claim(self):
        ledger = _ledger_with(
            "app.open", ActionState.VERIFIED, arguments={"app_name": "Chrome"}
        )
        decision = enforce("I've opened Chrome.", ledger)
        self.assertFalse(decision.modified)
        self.assertEqual(decision.claims[0].verdict, ClaimVerdict.SUPPORTED)

    def test_unverified_side_effect_is_downgraded_not_asserted(self):
        ledger = _ledger_with(
            "app.open",
            ActionState.SUCCEEDED_UNVERIFIED,
            arguments={"app_name": "Chrome"},
        )
        decision = enforce("I've opened Chrome.", ledger)
        self.assertTrue(decision.modified)
        self.assertEqual(decision.claims[0].verdict, ClaimVerdict.UNVERIFIED)
        self.assertIn("couldn't confirm", decision.text)

    def test_internal_tool_may_rely_on_return_value(self):
        # Reading the clock has no external postcondition to verify.
        ledger = _ledger_with(
            "datetime.current",
            ActionState.SUCCEEDED_UNVERIFIED,
            side_effect=SideEffect.NONE,
            contract=SuccessContract.RETURN_VALUE,
        )
        record = ledger.records()[0]
        self.assertTrue(record.proves_completion)

    def test_side_effecting_tool_cannot_self_certify(self):
        # Even declaring RETURN_VALUE, a destructive tool needs verification.
        ledger = _ledger_with(
            "file.delete",
            ActionState.SUCCEEDED_UNVERIFIED,
            side_effect=SideEffect.DESTRUCTIVE,
            contract=SuccessContract.RETURN_VALUE,
        )
        record = ledger.records()[0]
        self.assertFalse(record.proves_completion)


class ContradictedClaimTests(unittest.TestCase):
    def test_failed_execution_contradicts_success_claim(self):
        ledger = _ledger_with(
            "app.open",
            ActionState.FAILED,
            arguments={"app_name": "Chrome"},
            message="No such application",
        )
        decision = enforce("I've opened Chrome.", ledger)
        self.assertTrue(decision.modified)
        self.assertEqual(decision.claims[0].verdict, ClaimVerdict.CONTRADICTED)
        self.assertIn("didn't work", decision.text)

    def test_denied_permission_is_reported_as_denial(self):
        ledger = _ledger_with("file.delete", ActionState.DENIED)
        decision = enforce("I deleted it.", ledger)
        self.assertIn("permitted", decision.text.lower())

    def test_timeout_is_reported_as_timeout(self):
        ledger = _ledger_with("app.open", ActionState.TIMED_OUT)
        decision = enforce("I opened it.", ledger)
        self.assertIn("timed out", decision.text.lower())

    def test_cancelled_is_reported_as_cancelled(self):
        ledger = _ledger_with("app.open", ActionState.CANCELLED)
        decision = enforce("I opened it.", ledger)
        self.assertIn("cancelled", decision.text.lower())


class PartialCompletionTests(unittest.TestCase):
    def test_good_sentences_survive_alongside_a_corrected_one(self):
        ledger = _ledger_with("app.open", ActionState.VERIFIED,
                              arguments={"app_name": "Chrome"})
        decision = enforce(
            "I've opened Chrome. I also sent the email.", ledger
        )
        self.assertTrue(decision.modified)
        self.assertIn("opened Chrome", decision.text)
        self.assertNotIn("sent the email", decision.text)

    def test_summary_reports_mixed_outcomes_truthfully(self):
        ledger = ExecutionLedger()
        ok = ledger.start("app.open", {"app_name": "Chrome"},
                          side_effect=SideEffect.LOCAL_SYSTEM)
        ledger.finish(ok, state=ActionState.VERIFIED,
                      verification_performed=True, verification_passed=True)
        bad = ledger.start("email.send", {"target": "tim"},
                           side_effect=SideEffect.EXTERNAL)
        ledger.finish(bad, state=ActionState.FAILED, message="not authenticated")

        summary = render_action_summary(ledger)
        self.assertIn("Done", summary)
        # The failure must be audible as a failure. A bare cause fragment
        # ("not authenticated") gets prefixed so it cannot be misheard as a
        # passing remark -- and the cause is still carried.
        self.assertIn("didn't go through", summary.lower())
        self.assertIn("not authenticated", summary.lower())


class LedgerQueryTests(unittest.TestCase):
    def test_ledger_separates_executed_from_verified(self):
        ledger = _ledger_with("app.open", ActionState.SUCCEEDED_UNVERIFIED)
        self.assertEqual(len(ledger.completed_actions()), 0)
        self.assertEqual(len(ledger.unverified_actions()), 1)

    def test_summary_is_serializable(self):
        ledger = _ledger_with("app.open", ActionState.VERIFIED)
        summary = ledger.summary()
        self.assertEqual(summary["executions"], 1)
        self.assertIn("app.open", summary["completed"])
        self.assertIsInstance(ledger.as_dicts()[0]["state"], str)


if __name__ == "__main__":
    unittest.main()
