"""Numbered on-screen targets (set-of-marks) for computer use, 2026-10-12."""
import json

import computer_use as cu
import ui_targets
from tests.test_computer_use import FakeEnv, ScriptedLadder

T = ui_targets.Target


def _marks(*targets, space=(960, 540)):
    return lambda: (list(targets), space)


def _agent(env, ladder, marks):
    return cu.ComputerUseAgent(env=env, ladder=ladder, verify=False, marks=marks)


def test_click_on_a_mark_lands_on_its_center_in_input_pixels():
    env = FakeEnv()
    # UIA space is half the input size (e.g. a DPI-unaware process): must scale.
    marks = _marks(T(1, "button", "Save", 100, 100, 140, 120), T(2, "edit", "Search", 300, 40, 500, 60))
    ladder = ScriptedLadder({"action": "click", "mark": 1, "confidence": 0.9}, {"action": "done", "summary": "ok"})
    _agent(env, ladder, marks).run("save it", max_steps=3)
    assert env.calls[0] == ("click", 240, 220, "left", 1)


def test_prompt_lists_targets():
    env = FakeEnv()
    ladder = ScriptedLadder({"action": "done", "summary": "ok"})
    _agent(env, ladder, _marks(T(7, "link", "Assignments", 0, 0, 50, 20))).run("x", max_steps=1)
    assert '[7] link "Assignments"' in ladder.prompts[0]


def test_type_with_mark_clicks_the_field_first():
    env = FakeEnv()
    marks = _marks(T(3, "edit", "Search", 300, 40, 500, 60))
    ladder = ScriptedLadder({"action": "type", "mark": 3, "text": "hello", "confidence": 0.9},
                            {"action": "done", "summary": "ok"})
    _agent(env, ladder, marks).run("search hello", max_steps=3)
    assert env.calls[0][0] == "click" and env.calls[1] == ("type", "hello")


def test_mark_name_drives_the_risk_check():
    env = FakeEnv(confirm=False)
    marks = _marks(T(4, "button", "Submit", 10, 10, 60, 30))
    # The model calls it something innocent; the real element is "Submit".
    ladder = ScriptedLadder({"action": "click", "mark": 4, "target": "the blue thing", "confidence": 0.9})
    result = _agent(env, ladder, marks).run("finish", max_steps=2)
    assert env.confirmations and result.status == "cancelled"
    assert not [c for c in env.calls if c[0] == "click"]


def test_unknown_mark_fails_without_clicking():
    env = FakeEnv()
    ladder = ScriptedLadder({"action": "click", "mark": 99, "confidence": 0.9}, {"action": "done", "summary": "ok"})
    result = _agent(env, ladder, _marks(T(1, "button", "OK", 0, 0, 10, 10))).run("x", max_steps=3)
    assert not [c for c in env.calls if c[0] == "click"]
    assert "no box numbered 99" in result.steps[0].result


def test_no_marks_falls_back_to_coordinates():
    env = FakeEnv()
    ladder = ScriptedLadder({"action": "click", "x": 500, "y": 500, "confidence": 0.9}, {"action": "done", "summary": "ok"})
    _agent(env, ladder, lambda: ([], (0, 0))).run("x", max_steps=3)
    assert env.calls[0][0] == "click"
    assert "none detected" in ladder.prompts[0]


def test_build_targets_filters_and_orders():
    raw = [
        ("button", "OK", (10, 100, 60, 120), False),
        ("button", "OK", (11, 101, 61, 121), False),        # near-duplicate
        ("button", "", (0, 0, 2, 2), False),                 # too small
        ("document", "page", (0, 0, 1000, 1000), False),     # giant pane
        ("edit", "Name", (10, 20, 200, 40), True),
    ]
    targets = ui_targets.build_targets(raw, (1000, 1000))
    assert [t.name for t in targets] == ["Name", "OK"]
    assert targets[0].mark == 1 and targets[0].focused
    assert "(focused)" in targets[0].label()


def test_draw_marks_returns_same_size_image():
    from PIL import Image
    img = Image.new("RGB", (400, 200), "white")
    out = ui_targets.draw_marks(img, [T(1, "button", "OK", 10, 10, 50, 30)], (400, 200))
    assert out.size == img.size and out is not img


def test_models_exhausted(monkeypatch):
    monkeypatch.setattr(cu, "_default_models", lambda: ("a", "b"))
    monkeypatch.setattr(cu, "_backup_models", lambda: ())
    monkeypatch.setattr(cu, "_SHARED_PARKED", {"a": 200.0, "b": 150.0})
    assert cu.models_exhausted(now=100.0)
    assert cu.seconds_until_a_model_is_ready(now=100.0) == 50.0
    assert not cu.models_exhausted(now=160.0)


def test_ladder_skips_a_provider_with_a_bad_key():
    calls = []

    def call(model, prompt, png):
        calls.append(model)
        if model == "groq:x":
            raise RuntimeError('401 groq: {"error":{"message":"Invalid API Key"}}')
        return "ok"

    ladder = cu.ModelLadder(("groq:x", "nvidia:y"), call=call, shared=False)
    assert ladder.ask("p", b"") == "ok"
    assert calls == ["groq:x", "nvidia:y"]
    assert ladder.ask("p", b"") == "ok" and calls[-1] == "nvidia:y" and calls.count("groq:x") == 1
