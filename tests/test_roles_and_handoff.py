"""2026-10-12: Groq fast lane, Claude coding handoff, model roles."""
import types


class Resp:
    def __init__(self, code, body=None):
        self.status_code = code
        self._body = body or {}
    def json(self):
        return self._body


def test_fast_lane_off_without_key(monkeypatch):
    import fast_lane
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    assert fast_lane.answer("hey") is None


def test_fast_lane_answers_and_strips_thinking(monkeypatch):
    import fast_lane
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    monkeypatch.setattr(fast_lane, "_benched_until", 0.0)
    monkeypatch.setattr(fast_lane, "_history", lambda limit=4: [])
    sent = {}
    def post(url, headers=None, json=None, timeout=None):
        sent.update(json)
        return Resp(200, {"choices": [{"message": {"content": "<think>hmm</think>Evening, sir."}}]})
    assert fast_lane.answer("hey jarvis", post=post) == "Evening, sir."
    assert sent["messages"][0]["role"] == "system" and "NO tools" in sent["messages"][0]["content"]


def test_fast_lane_benches_on_rate_limit(monkeypatch):
    import fast_lane
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    monkeypatch.setattr(fast_lane, "_benched_until", 0.0)
    monkeypatch.setattr(fast_lane, "_history", lambda limit=4: [])
    assert fast_lane.answer("hey", post=lambda *a, **k: Resp(429)) is None
    assert not fast_lane.enabled()
    monkeypatch.setattr(fast_lane, "_benched_until", 0.0)


def test_router_uses_fast_lane_for_chitchat(monkeypatch):
    import fast_lane, router
    monkeypatch.setattr(fast_lane, "answer", lambda p, **k: "Doing well, sir.")
    assert router.try_local_model("hey, how are you?") == "Doing well, sir."
    # tool-ish requests never reach the fast lane
    assert router.try_local_model("open spotify") is None


def test_coding_requests_go_to_strong_ladder():
    import gemini_client as gc
    assert gc._looks_hard("build me a discord bot that posts valorant stats")
    assert gc._looks_hard("fix the bug in my flask app")
    assert not gc._looks_hard("what's the capital of France")


def test_handoff_is_in_catalog_and_verified_by_its_report():
    from agent import catalog
    spec = catalog.get("coding.handoff")
    assert spec is not None and spec.verification == "screen_check"


def test_handoff_falls_back_to_browser(monkeypatch, tmp_path):
    import coding_handoff as ch
    monkeypatch.setattr(ch, "HANDOFF_DIR", tmp_path)
    monkeypatch.setattr(ch, "claude_code_path", lambda: "")
    monkeypatch.setattr(ch, "_copy_to_clipboard", lambda text: True)
    import webbrowser
    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda url: opened.append(url) or True)
    result = ch.hand_off_to_claude("Build a Flask app that tracks my Valorant matches with a SQLite DB.")
    assert result["verified"] and result["route"] == "browser"
    assert opened == [ch.CLAUDE_WEB]
    saved = list(tmp_path.glob("task-*.md"))
    assert saved and "Valorant" in saved[0].read_text()


def test_handoff_rejects_empty_task(tmp_path, monkeypatch):
    import coding_handoff as ch
    monkeypatch.setattr(ch, "HANDOFF_DIR", tmp_path)
    assert ch.hand_off_to_claude("hi")["status"] == "needs_user"


def test_computer_use_backup_order(monkeypatch):
    import computer_use
    for key in ("GROQ_API_KEY", "NVIDIA_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(key, "x")
    monkeypatch.delenv("OPENROUTER_VISION_MODEL", raising=False)
    monkeypatch.setenv("COMPUTER_USE_BACKUPS", "groq,nvidia,openrouter")
    names = [m.split(":")[0] for m in computer_use._backup_models()]
    assert names[:3] == ["groq", "nvidia", "openrouter"]


def test_screen_tasks_hide_raw_mouse_tools():
    import gemini_client as gc
    seen = {}

    class Inner:
        model = "m"
        def send(self, prompt, *, tool_results=(), tools=()):
            seen["tools"] = [t["name"] for t in tools]
            return "ok"

    wrapped = gc._ScreenTaskClient(Inner())
    wrapped.send("x", tools=[{"name": "mouse.click"}, {"name": "computer.operate"}, {"name": "screen.look"}])
    assert seen["tools"] == ["computer.operate", "screen.look"]
    assert wrapped.model == "m"
    assert gc._is_screen_task("On my screen, open Settings")
    assert not gc._is_screen_task("what's the weather")


def test_retired_model_is_benched_for_good():
    import free_brain
    secs = free_brain.mark_failure("nvidia", '410 nvidia: {"title":"Gone","detail":"The model has reached its end of life"}', now=0.0)
    assert secs >= 24 * 3600
    free_brain.reset_cooldowns()


import pytest


@pytest.mark.parametrize("prompt", [
    "What's the capital of Australia?", "Explain in one sentence why the sky is blue.",
    "How many legs does a spider have", "hey jarvis", "define entropy", "What is 17 times 23?",
])
def test_fast_lane_takes_self_contained_questions(prompt):
    import router
    assert router.suits_fast_lane(prompt)


@pytest.mark.parametrize("prompt", [
    "What's on my calendar tomorrow?", "What's the weather in Chicago?", "who won the game last night",
    "open spotify", "what's my name", "build me a discord bot", "what's the latest iphone",
    "On my screen, click the blue button", "what time is it",
])
def test_fast_lane_skips_tools_personal_and_live(prompt):
    import router
    assert not router.suits_fast_lane(prompt)


def test_embed_breaker_and_cache(monkeypatch):
    import semantic_memory as sm
    sm.reset_breaker()
    calls = []

    class Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"embedding": [0.1, 0.2]}'

    def ok(req, timeout=None):
        calls.append(req.full_url)
        return Resp()

    monkeypatch.setattr(sm.urllib.request, "urlopen", ok)
    assert sm.embed("hello") == [0.1, 0.2]
    assert sm.embed("hello") == [0.1, 0.2] and len(calls) == 1      # cached
    assert "127.0.0.1" in calls[0] or "localhost" not in calls[0]

    def down(req, timeout=None):
        raise OSError("refused")

    monkeypatch.setattr(sm.urllib.request, "urlopen", down)
    assert sm.embed("new text") is None
    monkeypatch.setattr(sm.urllib.request, "urlopen", ok)
    assert sm.embed("another") is None   # breaker open: no 4-second waits per message
    sm.reset_breaker()


def test_genai_clients_are_reused(monkeypatch):
    import genai_factory
    built = []
    monkeypatch.setattr(genai_factory, "_clients", {})
    monkeypatch.setattr(genai_factory, "_build_client", lambda t: built.append(t) or object())
    a = genai_factory.make_client(40)
    b = genai_factory.make_client(40)
    c = genai_factory.make_client(60)
    assert a is b and a is not c and built == [40, 60]
