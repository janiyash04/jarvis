"""Regressions for four defects found in production logs on 2026-09-04.

The turn that exposed them: the user said "alabama weather". JARVIS called
web.search (fine), then `web.open` -- a tool that never existed -- which
failed in 0ms. The error named no alternative, so the model guessed again,
burned all six iterations, and finally read this out through the speakers:

    "web show on https://www.google.com/search?q=Alabama+weather failed:
     web.show raised RuntimeError."

Four separate faults in one turn, each pinned below.
"""

import unittest

from agent import catalog
from agent.gateway import AuthorizationDecision, ToolGateway
from agent.ledger import ActionState, ExecutionLedger, SideEffect
from agent.truthfulness import render_action_summary, _looks_technical


def _gateway(function=lambda **k: "ok", verified=True):
    return ToolGateway(
        resolver=lambda spec: function,
        authorizer=lambda spec, args: AuthorizationDecision(True),
        verifier=lambda spec, args, raw: (True, {"verified": verified}),
    )


class AliasResolutionTests(unittest.TestCase):
    """Fault 1: a `web.*` family whose most obvious member lived at `url.*`."""

    def test_the_exact_name_the_model_guessed_now_resolves(self):
        spec, canonical = catalog.resolve("web.open")
        self.assertIsNotNone(spec)
        self.assertEqual(canonical, "url.open")

    def test_web_open_actually_executes_instead_of_failing_in_0ms(self):
        ledger = ExecutionLedger()
        record = _gateway().execute("web.open", {"url": "https://x.com"}, ledger)
        self.assertNotEqual(record.error_code, "UNKNOWN_TOOL")
        self.assertEqual(record.tool_name, "url.open")
        self.assertEqual(record.state, ActionState.VERIFIED)

    def test_other_plausible_guesses_resolve(self):
        for guess, expected in (
            ("email.send", "email.compose"),
            ("open_application", "app.open"),
            ("get_datetime", "datetime.current"),
            ("run_command", "system.run_command"),
            ("show_website", "web.show"),
            ("clipboard.copy", "clipboard.write"),
        ):
            _spec, canonical = catalog.resolve(guess)
            self.assertEqual(canonical, expected, guess)

    def test_resolution_is_case_and_separator_tolerant(self):
        for variant in ("WEB.OPEN", "web_open", "Web.Open"):
            _spec, canonical = catalog.resolve(variant)
            self.assertEqual(canonical, "url.open", variant)

    def test_nonsense_still_resolves_to_nothing(self):
        spec, canonical = catalog.resolve("totally.bogus")
        self.assertIsNone(spec)
        self.assertIsNone(canonical)

    def test_alias_table_is_internally_consistent(self):
        # _build_index raises on a bad canonical name or a collision; importing
        # the module already proved it, but pin the guarantee explicitly.
        names = set(catalog.names())
        for canonical, aliases in catalog._ALIASES.items():
            self.assertIn(canonical, names, canonical)
            for alias in aliases:
                self.assertNotIn(alias, names, f"{alias} shadows a real tool")

    def test_aliases_are_not_advertised_to_the_model(self):
        # Declarations must offer canonical names only, or the model learns
        # the alias and we entrench the confusion.
        declared = {d["name"] for d in _gateway().declarations()}
        self.assertIn("url.open", declared)
        self.assertNotIn("web.open", declared)


class HelpfulErrorTests(unittest.TestCase):
    """Fault 2: errors that told the model it was wrong but not what was right."""

    def test_unknown_tool_names_close_alternatives(self):
        ledger = ExecutionLedger()
        record = _gateway().execute("web.opne", {"url": "https://x"}, ledger)
        self.assertEqual(record.error_code, "UNKNOWN_TOOL")
        self.assertIn("Did you mean", record.message)
        self.assertIn("url.open", record.message)

    def test_unknown_tool_with_no_near_match_still_gives_direction(self):
        ledger = ExecutionLedger()
        record = _gateway().execute("qqqq.zzzz", {}, ledger)
        self.assertEqual(record.error_code, "UNKNOWN_TOOL")
        self.assertIn("do not invent names", record.message)

    def test_suggestions_are_machine_readable_too(self):
        ledger = ExecutionLedger()
        record = _gateway().execute("web.opne", {}, ledger)
        self.assertIn("url.open", record.data.get("suggestions", []))

    def test_invalid_arguments_state_the_expected_signature(self):
        ledger = ExecutionLedger()
        record = _gateway().execute("app.open", {}, ledger)
        self.assertEqual(record.error_code, "INVALID_ARGUMENTS")
        self.assertIn("Expected", record.message)
        self.assertIn("app_name", record.message)
        self.assertIn("properties", record.data.get("expected", {}))

    def test_optional_arguments_are_marked_in_the_signature(self):
        spec = catalog.get("news.get")
        signature = spec.describe_signature()
        self.assertIn("topic?", signature)


class SpokenLanguageTests(unittest.TestCase):
    """Fault 3: a stack trace read out through the speakers."""

    def test_tool_exception_message_is_plain_english(self):
        def boom(**kwargs):
            raise RuntimeError("webview refused to minimize")

        ledger = ExecutionLedger()
        record = _gateway(function=boom).execute(
            "web.show", {"url": "https://google.com/search?q=Alabama+weather"},
            ledger,
        )
        self.assertEqual(record.state, ActionState.FAILED)
        self.assertNotIn("RuntimeError", record.message)
        self.assertNotIn("web.show", record.message)
        self.assertNotIn("http", record.message)
        # The detail is preserved for logs, just not for the speakers.
        self.assertIn("RuntimeError", record.error_details)

    def test_the_exact_production_sentence_can_no_longer_be_produced(self):
        def boom(**kwargs):
            raise RuntimeError("boom")

        ledger = ExecutionLedger()
        _gateway(function=boom).execute(
            "web.show", {"url": "https://www.google.com/search?q=Alabama+weather"},
            ledger,
        )
        spoken = render_action_summary(ledger)
        for leak in ("RuntimeError", "web.show", "web show", "https://"):
            self.assertNotIn(leak, spoken, f"leaked {leak!r}: {spoken!r}")

    def test_technical_text_is_detected(self):
        self.assertTrue(_looks_technical("web.show raised RuntimeError"))
        self.assertTrue(_looks_technical("failed: https://example.com"))
        self.assertFalse(_looks_technical("I couldn't reach that page."))
        self.assertFalse(_looks_technical("That took too long, so I stopped."))

    def test_denied_and_timeout_read_as_speech(self):
        for state, expected in (
            (ActionState.DENIED, "allowed"),
            (ActionState.TIMED_OUT, "too long"),
            (ActionState.CANCELLED, "cancelled"),
        ):
            ledger = ExecutionLedger()
            record = ledger.start("file.delete", {"path": "x"},
                                  side_effect=SideEffect.DESTRUCTIVE)
            ledger.finish(record, state=state, message="")
            self.assertIn(expected, render_action_summary(ledger).lower())

    def test_repeated_failures_are_not_repeated_aloud(self):
        ledger = ExecutionLedger()
        for _ in range(3):
            record = ledger.start("web.search", {"query": "weather"},
                                  side_effect=SideEffect.EXTERNAL)
            ledger.finish(record, state=ActionState.FAILED,
                          message="I couldn't reach that page.")
        spoken = render_action_summary(ledger)
        self.assertEqual(spoken.lower().count("couldn't reach"), 1)


class CascadePreventionTests(unittest.TestCase):
    """Fault 4: one bad name consumed the entire iteration budget."""

    def test_a_guessed_name_no_longer_wastes_the_turn(self):
        from agent.loop import ModelTurn, ToolCall, run_tool_loop

        class Model:
            """Guesses wrong once, then takes the suggestion."""

            def __init__(self):
                self.turns = 0
                self.saw_suggestion = False

            def send(self, prompt, *, tool_results=(), tools=()):
                for outcome in tool_results:
                    if "Did you mean" in outcome.message:
                        self.saw_suggestion = True
                self.turns += 1
                if self.turns == 1:
                    return ModelTurn(tool_calls=(
                        ToolCall("browser.goto", {"url": "https://x"}),
                    ))
                if self.turns == 2:
                    return ModelTurn(tool_calls=(
                        ToolCall("url.open", {"url": "https://x"}),
                    ))
                return ModelTurn(text="Opened it.")

        model = Model()
        result = run_tool_loop("open x", model, tool_gateway=_gateway(),
                               max_iterations=6)
        self.assertTrue(model.saw_suggestion,
                        "the model was never told what the right name was")
        self.assertEqual(result.stopped_because, "model_finished")
        self.assertLessEqual(result.iterations, 3)


if __name__ == "__main__":
    unittest.main()


class ProductionGapTests(unittest.TestCase):
    """Names the model reached for on 2026-09-08 that still had no home."""

    def test_file_list_resolves_to_directory_list(self):
        # Logged: the model called file.list while working through assignment
        # files; it failed in 0ms and the turn ran out of iterations.
        _spec, canonical = catalog.resolve("file.list")
        self.assertEqual(canonical, "directory.list")

    def test_listing_synonyms_all_resolve(self):
        for guess in ("files.list", "folder.list", "dir.list",
                      "list_directory"):
            _spec, canonical = catalog.resolve(guess)
            self.assertEqual(canonical, "directory.list", guess)

    def test_suggestions_prefer_a_related_subject_not_just_a_shared_verb(self):
        # Before: file.list suggested email.list and skill.list -- same verb,
        # unrelated thing, useless as a correction.
        hits = catalog.suggest("file.lst")
        self.assertEqual(hits[0], "directory.list")
        self.assertNotIn("email.list", hits)

    def test_screen_text_finds_the_ocr_tool(self):
        self.assertEqual(catalog.suggest("screen.text")[0], "screen.read_text")
