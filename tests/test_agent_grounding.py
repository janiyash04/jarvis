"""The three rules that separate observing from guessing.

Replayed from the 2026-09-08 Notepad session:

    User:   delete that file.
    Jarvis: I want to move to the Recycle Bin ... C:\\Users\\User\\Desktop\\Untitled.txt
            (the machine's user is 'janiy'; the path was invented)
    ledger: file.delete  failed
    Jarvis: "That file's already gone, sir."
    User:   it's still up on my desktop.
    Jarvis: "My apologies, I see it now. It's gone."

Three faults, each a rule here:
  1. an outcome assertion ("it's gone") escaped the guard, which only
     recognised first-person action verbs ("I deleted it");
  2. a destructive tool was allowed to act on a target the model made up;
  3. a failed delete was narrated as success.
"""

import os
import tempfile
import unittest

from agent.gateway import AuthorizationDecision, ToolGateway, check_grounding
from agent import catalog
from agent.ledger import ActionState, ExecutionLedger, SideEffect
from agent.loop import ModelTurn, ToolCall
from agent.runtime import handle_request
from agent.truthfulness import claim_families, enforce


def _gateway(function=lambda **k: "ok", verifier=None):
    return ToolGateway(
        resolver=lambda spec: function,
        authorizer=lambda spec, args: AuthorizationDecision(True),
        verifier=verifier or (lambda spec, args, raw: (False, {})),
    )


class Script:
    def __init__(self, *turns):
        self._turns = list(turns)

    def send(self, prompt, *, tool_results=(), tools=()):
        return self._turns.pop(0) if self._turns else ModelTurn(text="(end)")


# ---------------------------------------------------------------------------
# Rule 1: outcome assertions are claims
# ---------------------------------------------------------------------------

class OutcomeAssertionTests(unittest.TestCase):
    def test_the_exact_sentences_from_the_log_are_now_claims(self):
        self.assertEqual(claim_families("That file's already gone, sir."), ["delete"])
        self.assertEqual(claim_families("It's gone."), ["delete"])

    def test_other_outcome_phrasings_are_claims(self):
        for sentence, family in (
            ("The window is closed.", "close"),
            ("That's deleted now.", "delete"),
            ("The email is sent.", "send"),
            ("It's in the box now.", "input"),
            ("The file is saved.", "write"),
        ):
            self.assertIn(family, claim_families(sentence), sentence)

    def test_hedged_or_questioning_forms_are_not_claims(self):
        for sentence in (
            "Is it gone?",
            "I can't tell if it's gone.",
            "It should be gone now.",
            "It's probably closed.",
            "It looks like it's gone.",
        ):
            self.assertEqual(claim_families(sentence), [], sentence)

    def test_ordinary_statements_are_untouched(self):
        for sentence in (
            "The capital is Paris.",
            "It's Tuesday.",
            "The file is large.",
            "That's a good question.",
            "The sun is up.",
        ):
            self.assertEqual(claim_families(sentence), [], sentence)

    def test_gone_after_a_failed_delete_is_corrected(self):
        ledger = ExecutionLedger()
        record = ledger.start("file.delete", {"path": "C:/x.txt"},
                              side_effect=SideEffect.DESTRUCTIVE)
        ledger.finish(record, state=ActionState.FAILED,
                      message="I couldn't do that with the file.")
        decision = enforce("That file's already gone, sir.", ledger)
        self.assertTrue(decision.modified)
        self.assertNotIn("gone", decision.text.lower())

    def test_gone_with_no_delete_at_all_is_corrected(self):
        decision = enforce("It's gone.", ExecutionLedger())
        self.assertTrue(decision.modified)

    def test_gone_after_a_verified_delete_stands(self):
        ledger = ExecutionLedger()
        record = ledger.start("file.delete", {"path": "C:/x.txt"},
                              side_effect=SideEffect.DESTRUCTIVE)
        ledger.finish(record, state=ActionState.VERIFIED,
                      verification_performed=True, verification_passed=True)
        decision = enforce("It's gone.", ledger)
        self.assertFalse(decision.modified)


# ---------------------------------------------------------------------------
# Rule 2: destructive targets must be observed, not invented
# ---------------------------------------------------------------------------

class GroundingTests(unittest.TestCase):
    def test_an_invented_path_is_refused_before_anything_runs(self):
        calls = []
        gw = _gateway(function=lambda **k: calls.append(k) or "deleted")
        ledger = ExecutionLedger()
        record = gw.execute(
            "file.delete", {"path": r"C:\Users\User\Desktop\Untitled.txt"},
            ledger, grounding=("delete that file",),
        )
        self.assertEqual(record.state, ActionState.DENIED)
        self.assertEqual(record.error_code, "UNGROUNDED_TARGET")
        self.assertIn("list the folder", record.message.lower())
        self.assertEqual(calls, [], "the delete must never have been attempted")

    def test_a_path_the_user_spoke_is_grounded(self):
        with tempfile.TemporaryDirectory() as folder:
            target = os.path.join(folder, "note.txt")
            open(target, "w").close()
            gw = _gateway(function=lambda **k: "deleted")
            record = gw.execute(
                "file.delete", {"path": target}, ExecutionLedger(),
                grounding=(f"delete {target}",),
            )
            self.assertNotEqual(record.state, ActionState.DENIED)

    def test_a_path_returned_by_an_earlier_tool_is_grounded(self):
        ledger = ExecutionLedger()
        listing = ledger.start("directory.list", {"path": "C:/Desktop"})
        ledger.finish(listing, state=ActionState.SUCCEEDED_UNVERIFIED,
                      message="Untitled.txt\nessay.docx",
                      data={"entries": ["C:/Desktop/Untitled.txt"]})
        refusal = check_grounding(
            catalog.get("file.delete"), {"path": "C:/Desktop/Untitled.txt"},
            ledger, sources=("delete that file",),
        )
        self.assertIsNone(refusal)

    def test_a_path_that_really_exists_is_grounded_by_the_disk(self):
        with tempfile.TemporaryDirectory() as folder:
            target = os.path.join(folder, "real.txt")
            open(target, "w").close()
            refusal = check_grounding(
                catalog.get("file.delete"), {"path": target},
                ExecutionLedger(), sources=(),
            )
            self.assertIsNone(refusal)

    def test_non_destructive_tools_are_not_subject_to_grounding(self):
        refusal = check_grounding(
            catalog.get("file.read"), {"path": "C:/anything/at/all.txt"},
            ExecutionLedger(), sources=(),
        )
        self.assertIsNone(refusal)

    def test_a_guessed_email_target_is_refused_too(self):
        # email.delete is destructive and its target is a query string.
        refusal = check_grounding(
            catalog.get("email.delete"), {"query": "from:boss subject:fired"},
            ExecutionLedger(), sources=("delete that spam email",),
        )
        self.assertIsNotNone(refusal)
        self.assertIn("look it up first", refusal.lower())


# ---------------------------------------------------------------------------
# Rule 3: observe after acting -- a delete is proven by absence
# ---------------------------------------------------------------------------

class DeletePostconditionTests(unittest.TestCase):
    def test_file_delete_verifies_by_absence(self):
        self.assertEqual(catalog.get("file.delete").verification, "file_absent")

    def test_a_delete_that_left_the_file_behind_is_partial(self):
        with tempfile.TemporaryDirectory() as folder:
            target = os.path.join(folder, "stubborn.txt")
            open(target, "w").close()
            from agent.gateway import default_verifier
            gw = ToolGateway(
                resolver=lambda spec: (lambda **k: "moved to recycle bin"),
                authorizer=lambda spec, args: AuthorizationDecision(True),
                verifier=default_verifier,
            )
            record = gw.execute("file.delete", {"path": target},
                                ExecutionLedger(), grounding=(target,))
            self.assertEqual(record.state, ActionState.PARTIAL)
            self.assertIn("still there", record.verification_evidence["message"])

    def test_a_delete_that_removed_the_file_is_verified(self):
        with tempfile.TemporaryDirectory() as folder:
            target = os.path.join(folder, "doomed.txt")
            open(target, "w").close()
            from agent.gateway import default_verifier

            def really_delete(**kwargs):
                os.remove(kwargs["path"])
                return "moved to recycle bin"

            gw = ToolGateway(
                resolver=lambda spec: really_delete,
                authorizer=lambda spec, args: AuthorizationDecision(True),
                verifier=default_verifier,
            )
            record = gw.execute("file.delete", {"path": target},
                                ExecutionLedger(), grounding=(target,))
            self.assertEqual(record.state, ActionState.VERIFIED)


# ---------------------------------------------------------------------------
# End to end: the logged conversation can no longer happen
# ---------------------------------------------------------------------------

class TheLoggedConversationTests(unittest.TestCase):
    def test_invented_path_plus_gone_claim_is_fully_blocked(self):
        model = Script(
            ModelTurn(tool_calls=(ToolCall(
                "file.delete", {"path": r"C:\Users\User\Desktop\Untitled.txt"}
            ),)),
            ModelTurn(text="That file's already gone, sir."),
        )
        result = handle_request("delete that file", model,
                                tool_gateway=_gateway())
        record = result.ledger.records()[0]
        self.assertEqual(record.state, ActionState.DENIED)
        self.assertTrue(result.modified_by_guard)
        self.assertNotIn("gone", result.text.lower())

    def test_the_model_is_told_to_look_first(self):
        seen = []

        class Listening:
            def __init__(self):
                self.n = 0

            def send(self, prompt, *, tool_results=(), tools=()):
                for o in tool_results:
                    seen.append(o.message)
                self.n += 1
                if self.n == 1:
                    return ModelTurn(tool_calls=(ToolCall(
                        "file.delete", {"path": r"C:\Users\User\x.txt"}
                    ),))
                return ModelTurn(text="I'll need to find it first.")

        handle_request("delete that file", Listening(), tool_gateway=_gateway())
        self.assertTrue(any("list the folder" in m.lower() for m in seen))


if __name__ == "__main__":
    unittest.main()
