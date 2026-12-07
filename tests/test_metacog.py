"""Turn-level metacognition (metacog.py, 2026-10-08)."""

import types
import unittest
from unittest import mock

import metacog
from agent.ledger import ActionState


def _result(stopped="model_finished", records=(), guard=False):
    ledger = types.SimpleNamespace(records=lambda: tuple(records))
    return types.SimpleNamespace(
        trace=types.SimpleNamespace(stopped_because=stopped),
        loop=types.SimpleNamespace(stopped_because=stopped),
        ledger=ledger,
        modified_by_guard=guard,
    )


def _rec(name, state, message=""):
    return types.SimpleNamespace(tool_name=name, state=state, message=message, error_details=None)


class MetacogTests(unittest.TestCase):
    def setUp(self):
        metacog._history.clear()

    def test_clean_turn_is_not_a_struggle(self):
        r = metacog.review("what time is it", _result(records=[_rec("datetime.current", ActionState.VERIFIED)]))
        self.assertFalse(r.struggled)
        self.assertEqual(r.lesson, "")

    def test_failures_and_step_limit_produce_a_concrete_lesson(self):
        r = metacog.review("open blackboard", _result(
            "max_iterations", [_rec("url.open", ActionState.FAILED, "no attribute navigation_requested")]))
        self.assertTrue(r.struggled)
        self.assertIn("ran out of steps", r.lesson)
        self.assertIn("url.open", r.lesson)

    def test_provider_outage_is_not_blamed_on_the_approach(self):
        self.assertFalse(metacog.review("hi", _result("provider_error:ClientError")).struggled)

    def test_struggle_is_recorded_and_noted_for_the_next_turn(self):
        with mock.patch("mind.record_episode") as rec:
            metacog.observe_turn("open blackboard", _result("max_iterations"))
        rec.assert_called_once()
        note = metacog.context_note()
        self.assertIn("previous turn", note)
        self.assertEqual(metacog.context_note(now=10 ** 12), "")  # expires

    def test_self_assessment_is_honest(self):
        with mock.patch("mind.record_episode"):
            metacog.observe_turn("a", _result())
            metacog.observe_turn("b", _result("max_iterations", [_rec("web.search", ActionState.TIMED_OUT)]))
        with mock.patch.object(metacog, "_recent_episodes", return_value=[
            ("computer use: x", "completed: ok", ""), ("computer use: y", "partial: no", "clicks missed")]):
            text = metacog.self_assessment()
        self.assertIn("2 requests: 1 smooth, 1 rough", text)
        self.assertIn("web.search", text)
        self.assertIn("2 runs, 1 finished", text)
        self.assertIn("clicks missed", text)


if __name__ == "__main__":
    unittest.main()
