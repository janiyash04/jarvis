"""Closed-loop computer use (computer_use.py, 2026-10-08)."""

import json
import threading
import types
import unittest
import unittest.mock

import computer_use as cu


class FakeImage:
    def copy(self):
        return self

    def thumbnail(self, size):
        pass

    def save(self, buf, format=None):
        buf.write(b"png")


class FakeEnv:
    def __init__(self, title="Notepad", confirm=True):
        self.calls = []
        self.title = title
        self._confirm = confirm
        self.confirmations = []

    def capture(self):
        return FakeImage()

    def screen_size(self):
        return (1920, 1080)

    def active_window(self):
        return types.SimpleNamespace(title=self.title, handle=5)

    def click(self, x, y, button="left", clicks=1):
        self.calls.append(("click", x, y, button, clicks))
        return "Clicked."

    def move(self, x, y):
        self.calls.append(("move", x, y))
        return "Moved."

    def drag(self, *a):
        self.calls.append(("drag",) + a)
        return "Dragged."

    def scroll(self, x, y, clicks):
        self.calls.append(("scroll", x, y, clicks))
        return "Scrolled."

    def keys(self, combo):
        self.calls.append(("keys", combo))
        return "Pressed."

    def type(self, text):
        self.calls.append(("type", text))
        return "Typed."

    def open_app(self, name):
        self.calls.append(("open_app", name))
        return "Opened."

    def confirm(self, description):
        self.confirmations.append(description)
        return self._confirm

    def sleep(self, seconds):
        pass


class ScriptedLadder:
    def __init__(self, *replies):
        self.replies = [r if isinstance(r, str) else json.dumps(r) for r in replies]
        self.prompts = []

    def ask(self, prompt, png):
        self.prompts.append(prompt)
        return self.replies.pop(0)


VERIFIED = {"accomplished": True, "evidence": "file saved"}


class AgentTests(unittest.TestCase):
    def test_happy_path_maps_coordinates_and_verifies(self):
        env = FakeEnv()
        ladder = ScriptedLadder(
            {"action": "click", "x": 500, "y": 500, "target": "text area"},
            {"action": "type", "text": "hello", "target": "text area"},
            {"action": "key", "keys": "ctrl+s", "target": "editor"},
            {"action": "done", "summary": "Typed hello and saved."},
            VERIFIED,
        )
        result = cu.ComputerUseAgent(env, ladder).run("type hello and save", cancel=threading.Event())
        self.assertEqual(result.status, "completed")
        self.assertTrue(result.verified)
        self.assertEqual(env.calls[0][:3], ("click", 960, 540))
        self.assertIn(("type", "hello"), env.calls)
        self.assertIn("PREVIOUS ACTIONS", ladder.prompts[1])
        self.assertIn("click text area", ladder.prompts[1])

    def test_unverified_done_is_partial(self):
        env = FakeEnv()
        ladder = ScriptedLadder({"action": "done", "summary": "Done"}, {"accomplished": False, "evidence": "nothing"})
        result = cu.ComputerUseAgent(env, ladder).run("x", cancel=threading.Event())
        self.assertEqual(result.status, "partial")
        self.assertFalse(result.verified)

    def test_risky_click_needs_confirmation_flagged_by_model(self):
        env = FakeEnv(confirm=False)
        ladder = ScriptedLadder({"action": "click", "x": 10, "y": 10, "target": "button", "risky": True})
        result = cu.ComputerUseAgent(env, ladder).run("x", cancel=threading.Event())
        self.assertEqual(result.status, "cancelled")
        self.assertEqual(env.calls, [])
        self.assertEqual(len(env.confirmations), 1)

    def test_risky_click_caught_even_if_model_forgets(self):
        env = FakeEnv(confirm=False)
        ladder = ScriptedLadder({"action": "click", "x": 10, "y": 10, "target": "Send", "risky": False})
        result = cu.ComputerUseAgent(env, ladder).run("email bob", cancel=threading.Event())
        self.assertEqual(result.status, "cancelled")
        self.assertEqual(env.calls, [])

    def test_item_titles_containing_a_verb_are_not_risky(self):
        self.assertFalse(cu._is_risky({"action": "click", "target": "T6 Post: AR Demonstration item"}))
        self.assertTrue(cu._is_risky({"action": "click", "target": "Post"}))
        self.assertTrue(cu._is_risky({"action": "click", "target": "Submit assignment now please"}))
        self.assertTrue(cu._is_risky({"action": "click", "target": "Reply", "risky": True}))

    def test_confirmed_risky_action_runs(self):
        env = FakeEnv(confirm=True)
        ladder = ScriptedLadder(
            {"action": "click", "x": 10, "y": 10, "target": "Delete"},
            {"action": "done", "summary": "deleted"}, VERIFIED,
        )
        result = cu.ComputerUseAgent(env, ladder).run("x", cancel=threading.Event())
        self.assertEqual(result.status, "completed")
        self.assertEqual(len(env.calls), 1)

    def test_never_types_passwords(self):
        env = FakeEnv()
        ladder = ScriptedLadder({"action": "type", "text": "hunter2", "target": "Password field"})
        result = cu.ComputerUseAgent(env, ladder).run("log in", cancel=threading.Event())
        self.assertEqual(result.status, "needs_user")
        self.assertEqual(env.calls, [])

    def test_private_window_stops_before_any_screenshot_is_sent(self):
        env = FakeEnv(title="Chase Bank - Accounts")
        ladder = ScriptedLadder()
        result = cu.ComputerUseAgent(env, ladder).run("x", cancel=threading.Event())
        self.assertEqual(result.status, "needs_user")
        self.assertEqual(ladder.prompts, [])

    def test_repeating_the_same_action_stops(self):
        env = FakeEnv()
        same = {"action": "click", "x": 100, "y": 100, "target": "thing"}
        cont = {"decision": "continue", "assessment": "stuck", "advice": "try something else"}
        ladder = ScriptedLadder(same, same, same, cont, same)
        result = cu.ComputerUseAgent(env, ladder).run("x", cancel=threading.Event())
        self.assertEqual(result.status, "partial")
        self.assertEqual(len(env.calls), 3)
        self.assertIn("supervisor", ladder.prompts[3].lower())  # it reflected before giving up

    def test_cancel_stops_between_steps(self):
        env = FakeEnv()
        cancel = threading.Event()
        cancel.set()
        result = cu.ComputerUseAgent(env, ScriptedLadder()).run("x", cancel=cancel)
        self.assertEqual(result.status, "cancelled")

    def test_ask_user_and_fail_are_reported(self):
        r1 = cu.ComputerUseAgent(FakeEnv(), ScriptedLadder({"action": "ask_user", "text": "Which file?"})).run("x", cancel=threading.Event())
        self.assertEqual((r1.status, r1.message), ("needs_user", "Which file?"))
        r2 = cu.ComputerUseAgent(FakeEnv(), ScriptedLadder({"action": "fail", "text": "No such app"})).run("x", cancel=threading.Event())
        self.assertEqual(r2.status, "failed")

    def test_invalid_json_gets_a_retry_then_gives_up(self):
        result = cu.ComputerUseAgent(FakeEnv(), ScriptedLadder("nope", "nope", "nope")).run("x", cancel=threading.Event())
        self.assertEqual(result.status, "failed")

    def test_step_limit(self):
        env = FakeEnv()
        ladder = ScriptedLadder(*[{"action": "scroll", "x": 500, "y": 500, "direction": "down", "amount": i + 1} for i in range(3)])
        result = cu.ComputerUseAgent(env, ladder).run("x", max_steps=3, cancel=threading.Event())
        self.assertEqual(result.status, "partial")
        self.assertEqual(env.calls[0], ("scroll", 960, 540, -1))


class GreyImage(FakeImage):
    def __init__(self, level):
        self.level = level

    def convert(self, mode):
        return self

    def resize(self, size):
        return self

    def getdata(self):
        return [self.level] * (32 * 32)


class MetacognitionTests(unittest.TestCase):
    def test_plan_is_kept_and_shown_on_later_steps(self):
        env = FakeEnv()
        ladder = ScriptedLadder(
            {"action": "click", "x": 1, "y": 1, "target": "a", "plan": ["open site", "find form"]},
            {"action": "done", "summary": "ok"}, VERIFIED,
        )
        result = cu.ComputerUseAgent(env, ladder).run("x", cancel=threading.Event())
        self.assertEqual(result.plan, ["open site", "find form"])
        self.assertIn("1. open site", ladder.prompts[1])

    def test_low_confidence_action_is_held_once(self):
        env = FakeEnv()
        ladder = ScriptedLadder(
            {"action": "click", "x": 1, "y": 1, "target": "maybe this", "confidence": 0.2},
            {"action": "click", "x": 2, "y": 2, "target": "this one", "confidence": 0.9},
            {"action": "done", "summary": "ok"}, VERIFIED,
        )
        cu.ComputerUseAgent(env, ladder).run("x", cancel=threading.Event())
        self.assertEqual(len(env.calls), 1)  # the guess was never clicked
        self.assertIn("confidence 0.20", ladder.prompts[1])

    def test_no_visible_effect_is_noticed(self):
        env = FakeEnv()
        env.capture = lambda: GreyImage(100)  # screen never changes
        ladder = ScriptedLadder(
            {"action": "click", "x": 1, "y": 1, "target": "a"},
            {"action": "click", "x": 5, "y": 5, "target": "b"},
            {"action": "done", "summary": "ok"}, VERIFIED,
        )
        cu.ComputerUseAgent(env, ladder).run("x", cancel=threading.Event())
        self.assertIn("NO visible effect", ladder.prompts[1])

    def test_two_no_effect_actions_trigger_reflection_and_replan(self):
        env = FakeEnv()
        env.capture = lambda: GreyImage(100)
        ladder = ScriptedLadder(
            {"action": "click", "x": 1, "y": 1, "target": "a"},
            {"action": "click", "x": 5, "y": 5, "target": "b"},
            {"decision": "replan", "assessment": "clicks miss", "new_plan": ["use keyboard"], "advice": "press tab"},
            {"action": "done", "summary": "ok"}, VERIFIED,
        )
        result = cu.ComputerUseAgent(env, ladder).run("x", cancel=threading.Event())
        self.assertEqual(result.plan, ["use keyboard"])
        self.assertIn("press tab", ladder.prompts[3])
        self.assertEqual(result.reflections, ["clicks miss"])

    def test_reflection_can_ask_the_owner_or_stop(self):
        steps = [{"action": "scroll", "x": 500, "y": 500, "direction": "down", "amount": i + 1} for i in range(5)]
        ask = {"decision": "ask_user", "assessment": "need login", "question": "Can you log in?"}
        r = cu.ComputerUseAgent(FakeEnv(), ScriptedLadder(*steps, ask)).run("x", cancel=threading.Event())
        self.assertEqual((r.status, r.message), ("needs_user", "Can you log in?"))
        stop = {"decision": "stop", "assessment": "page doesn't exist"}
        r = cu.ComputerUseAgent(FakeEnv(), ScriptedLadder(*steps, stop)).run("x", cancel=threading.Event())
        self.assertEqual(r.status, "partial")
        self.assertIn("page doesn't exist", r.message)

    def test_past_lessons_are_in_the_prompt(self):
        env = FakeEnv()
        ladder = ScriptedLadder({"action": "fail", "text": "no"})
        agent = cu.ComputerUseAgent(env, ladder)
        with unittest.mock.patch.object(cu.ComputerUseAgent, "_past_lessons", return_value="use ctrl+l for the address bar"):
            agent.run("open a site", cancel=threading.Event())
        self.assertIn("use ctrl+l", ladder.prompts[0])


class HelperTests(unittest.TestCase):
    def test_coordinates_never_hit_the_failsafe_corner(self):
        self.assertEqual(cu.to_pixels(0, 0, 1920, 1080), (2, 2))
        self.assertEqual(cu.to_pixels(1000, 1000, 1920, 1080), (1917, 1077))
        self.assertEqual(cu.to_pixels("junk", None, 100, 100), (50, 50))

    def test_ladder_falls_through_on_quota(self):
        calls = []

        def call(model, prompt, png):
            calls.append(model)
            if model == "a":
                raise RuntimeError("429 RESOURCE_EXHAUSTED")
            return "{}"

        ladder = cu.ModelLadder(("a", "b"), call=call, shared=False)
        self.assertEqual(ladder.ask("p", b""), "{}")
        ladder.ask("p", b"")
        self.assertEqual(calls, ["a", "b", "b"])  # 'a' parked after the 429

    def test_overloaded_model_is_skipped_for_a_while(self):
        calls = []

        def call(model, prompt, png):
            calls.append(model)
            if model == "a":
                raise RuntimeError("503 UNAVAILABLE")
            return "{}"

        ladder = cu.ModelLadder(("a", "b"), call=call, shared=False)
        ladder.ask("p", b"")
        ladder.ask("p", b"")
        self.assertEqual(calls, ["a", "b", "b"])

    def test_health_is_remembered_across_runs_and_last_good_goes_first(self):
        cu._SHARED_PARKED.clear()
        cu._LAST_GOOD.clear()
        calls = []

        def call(model, prompt, png):
            calls.append(model)
            if model == "a":
                raise RuntimeError("The read operation timed out")
            return "{}"

        cu.ModelLadder(("a", "b", "c"), call=call).ask("p", b"")
        cu.ModelLadder(("a", "b", "c"), call=call).ask("p", b"")  # a NEW run
        self.assertEqual(calls, ["a", "b", "b"])
        cu._SHARED_PARKED.clear()
        cu.ModelLadder(("a", "b", "c"), call=call).ask("p", b"")
        self.assertEqual(calls[-1], "b")  # last good model tried first even after "a" recovers
        cu._LAST_GOOD.clear()

    def test_everything_parked_still_tries_one(self):
        cu._SHARED_PARKED.clear()
        ladder = cu.ModelLadder(("a",), call=lambda m, p, png: "{}")
        cu._SHARED_PARKED["a"] = 10 ** 12
        self.assertEqual(ladder.ask("p", b""), "{}")
        cu._SHARED_PARKED.clear()

    def test_parse_action_accepts_code_fences(self):
        self.assertEqual(cu._parse_action('```json\n{"action": "WAIT"}\n```')["action"], "wait")
        with self.assertRaises(ValueError):
            cu._parse_action('{"action": "rm -rf"}')

    def test_result_dict_matches_gateway_contract(self):
        d = cu.RunResult("partial", "m").as_dict()
        self.assertIn("verified", d)
        self.assertEqual(d["status"], "partial")

    def test_gateway_screen_check_uses_the_independent_flag(self):
        from agent.catalog import get
        from agent.gateway import default_verifier
        spec = get("computer.operate")
        self.assertEqual(spec.verification, "screen_check")
        self.assertEqual(default_verifier(spec, {}, {"verified": True, "message": "x"})[1]["verified"], True)
        self.assertEqual(default_verifier(spec, {}, {"verified": False})[1]["verified"], False)
        self.assertFalse(default_verifier(spec, {}, "text")[0])


if __name__ == "__main__":
    unittest.main()


class TextFirstTests(unittest.TestCase):
    """2026-11-07: steps are planned from the accessibility list by a fast
    text model; vision only when it asks for a screenshot."""

    def _targets(self):
        import ui_targets
        names = ["Search", "Play", "Pause", "Next", "Liked Songs"]
        return [ui_targets.Target(i + 1, "button", n, 10 * i, 10, 10 * i + 8, 18) for i, n in enumerate(names)], (100, 100)

    def test_text_model_drives_marked_steps_without_vision(self):
        env = FakeEnv(title="Spotify")
        vision = ScriptedLadder(VERIFIED)  # only the final check uses vision
        agent = cu.ComputerUseAgent(env, vision, marks=self._targets)
        agent.text_ladder = ScriptedLadder(
            {"action": "click", "mark": 2, "thought": "press play"},
            {"action": "done", "summary": "Playing."},
        )
        result = agent.run("play music", cancel=threading.Event())
        self.assertEqual(result.status, "completed")
        self.assertEqual(agent.text_steps, 2)
        self.assertEqual(agent.vision_steps, 0)
        self.assertEqual(env.calls[0][0], "click")
        self.assertIn("ACTIVE WINDOW: Spotify", agent.text_ladder.prompts[0])

    def test_need_screenshot_falls_back_to_vision(self):
        env = FakeEnv(title="Game")
        vision = ScriptedLadder({"action": "done", "summary": "ok"}, VERIFIED)
        agent = cu.ComputerUseAgent(env, vision, marks=self._targets)
        agent.text_ladder = ScriptedLadder({"action": "need_screenshot", "thought": "canvas"})
        result = agent.run("look at the game", cancel=threading.Event())
        self.assertEqual(result.status, "completed")
        self.assertEqual(agent.vision_steps, 1)

    def test_coordinate_click_from_text_model_is_rejected(self):
        env = FakeEnv()
        vision = ScriptedLadder({"action": "done", "summary": "ok"}, VERIFIED)
        agent = cu.ComputerUseAgent(env, vision, marks=self._targets)
        agent.text_ladder = ScriptedLadder({"action": "click", "x": 5, "y": 5})
        agent.run("x", cancel=threading.Event())
        self.assertEqual(agent.vision_steps, 1)
