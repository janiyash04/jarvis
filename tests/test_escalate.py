from types import SimpleNamespace

import pytest

import escalate
from agent.ledger import ActionState


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    escalate.reset()
    monkeypatch.delenv("LOCAL_FIRST", raising=False)
    yield
    escalate.reset()


@pytest.mark.parametrize("prompt", [
    "open spotify", "Pause the music", "volume to 30", "launch chrome please",
    "set a timer for 5 minutes", "close notepad",
])
def test_quick_commands(prompt):
    assert escalate.is_quick_command(prompt)


@pytest.mark.parametrize("prompt", [
    "why is the sky blue", "send an email to mom", "open chrome and then type hello",
    "delete my downloads folder", "click the submit button on my screen",
    "what do you think about the new game", "", "open " + "word " * 20,
])
def test_not_quick(prompt):
    assert not escalate.is_quick_command(prompt)


class _Rec(SimpleNamespace):
    pass


def _record(name, state, proves):
    return _Rec(tool_name=name, state=state, proves_completion=proves)


def _result(records, text="Done, sir.", stopped="model_finished", failed=False, modified=False):
    ledger = SimpleNamespace(records=lambda: tuple(records))
    return SimpleNamespace(
        text=text, ledger=ledger, provider_failed=failed,
        loop=SimpleNamespace(stopped_because=stopped),
        guard=SimpleNamespace(modified=modified),
    )


def test_verified_action_is_accepted():
    out = escalate.verify(_result([_record("app.open", ActionState.VERIFIED, True)]))
    assert out.text == "Done, sir." and out.reason == "verified"


def test_failed_action_escalates_with_note():
    out = escalate.verify(_result([
        _record("app.open", ActionState.VERIFIED, True),
        _record("media.control", ActionState.FAILED, False),
    ]))
    assert out.text is None
    assert "app.open (verified)" in out.note and "Do NOT repeat" in out.note


def test_no_tool_escalates():
    assert escalate.verify(_result([])).text is None


def test_guard_rewrite_escalates():
    out = escalate.verify(_result([_record("app.open", ActionState.VERIFIED, True)], modified=True))
    assert out.text is None


def test_model_asks_to_escalate():
    out = escalate.verify(_result([_record("app.open", ActionState.VERIFIED, True)], text="ESCALATE"))
    assert out.text is None


def test_provider_failure_escalates():
    assert escalate.verify(_result([], failed=True)).text is None


def test_off_mode_skips(monkeypatch):
    monkeypatch.setenv("LOCAL_FIRST", "off")
    called = []
    out = escalate.try_local_command("open spotify", lambda *a, **k: called.append(1))
    assert out.text is None and not called


def test_slow_local_model_gets_benched():
    for _ in range(3):
        escalate._record(True, 30.0, now=1000.0)
    assert escalate.benched(now=1001.0)
    assert not escalate.benched(now=1000.0 + 31 * 60)


def test_repeated_failures_get_benched():
    for ok in (False, False, True, False):
        escalate._record(ok, 2.0, now=50.0)
    assert escalate.benched(now=51.0)


def test_end_to_end_with_fake_turn(monkeypatch):
    # 2026-11-26: pin RAM pressure. In "auto" mode the local tier is skipped
    # above 85% RAM, so on a busy PC this test failed for reasons unrelated
    # to the code under test.
    monkeypatch.setattr(escalate, "memory_pressure", lambda: 0.5)
    provider = SimpleNamespace(model="qwen3:8b", history_turns=2)
    monkeypatch.setattr(escalate, "_local_provider", lambda: provider)
    monkeypatch.setattr(escalate, "_make_client", lambda p, t: "client")
    seen = {}

    def fake_turn(prompt, model, client=None):
        seen.update(prompt=prompt, model=model, client=client)
        return _result([_record("app.open", ActionState.VERIFIED, True)], text="Spotify is open.")

    out = escalate.try_local_command("open spotify", fake_turn)
    assert out.text == "Spotify is open."
    assert seen == {"prompt": "open spotify", "model": "qwen3:8b", "client": "client"}


def test_safe_client_filters_dangerous_tools():
    provider = SimpleNamespace(name="ollama", model="m", history_turns=0, base_url="http://x/v1",
                               api_key="", extra_headers=(), tool_token_budget=None)
    sent = {}

    class Resp:
        status_code = 200
        def json(self):
            return {"choices": [{"message": {"content": "ok"}}]}

    def post(url, headers=None, json=None, timeout=None):
        sent.update(json)
        return Resp()

    client = escalate._make_client(provider, 5)
    client._post = post
    from agent import catalog
    tools = [{"name": s.name, "description": "", "parameters": {}} for s in catalog.all_specs()]
    client.send("open spotify", tools=tools)
    names = {t["function"]["name"].replace("__", ".") for t in sent.get("tools", [])}
    assert "app.open" in names
    assert "computer.operate" not in names
    for name in names:
        spec = catalog.get(name)
        assert spec is not None and not spec.requires_confirmation
        assert spec.side_effect.value in ("none", "internal", "local")


@pytest.mark.parametrize("prompt", ["did you open spotify for me?", "can you tell me if you opened chrome", "what did you open"])
def test_questions_are_not_quick_commands(prompt):
    assert not escalate.is_quick_command(prompt)


@pytest.mark.parametrize("prompt", ["jarvis, open spotify", "please close notepad", "can you open chrome"])
def test_polite_imperatives_are_quick(prompt):
    assert escalate.is_quick_command(prompt)


def test_memory_pressure_disables_local(monkeypatch):
    monkeypatch.setattr(escalate, "memory_pressure", lambda: 0.92)
    assert not escalate.local_model_viable()
    monkeypatch.setattr(escalate, "memory_pressure", lambda: 0.5)
    assert escalate.local_model_viable()


def test_off_mode_disables_every_local_tier(monkeypatch):
    monkeypatch.setenv("LOCAL_FIRST", "off")
    monkeypatch.setattr(escalate, "memory_pressure", lambda: 0.1)
    assert not escalate.local_model_viable()
