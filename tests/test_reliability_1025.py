"""2026-10-25 reliability fixes: setting-state claims, power timeouts, cloud STT."""
import pytest

from agent import truthfulness as t
from agent.ledger import ExecutionLedger


@pytest.mark.parametrize("sentence", [
    "Screen timeout's set to thirty minutes.",
    "The volume is now at 40%.",
    "Wi-Fi is on.",
    "Dark mode is enabled.",
])
def test_setting_state_is_a_claim(sentence):
    assert "config_state" in t.claim_families(sentence)


@pytest.mark.parametrize("sentence", [
    "Should the screen timeout be set to 30?",
    "The meeting is at 5pm.",
    "I can set the screen timeout if you like.",
])
def test_non_setting_sentences_pass(sentence):
    assert "config_state" not in t.claim_families(sentence)


def test_unbacked_setting_claim_is_rewritten():
    decision = t.enforce("Screen timeout's set to thirty minutes.", ExecutionLedger())
    assert decision.modified
    assert "haven't actually checked or changed" in decision.text


def test_power_timeout_sets_and_reads_back(monkeypatch):
    import power_settings as ps
    state = {"ac": 600, "dc": 300}
    calls = []

    def fake_run(args):
        calls.append(args)
        if args[0] == "/change":
            state[args[1].rsplit("-", 1)[1]] = int(args[2]) * 60
            return ""
        return (f"Current AC Power Setting Index: 0x{state['ac']:08x}\n"
                f"Current DC Power Setting Index: 0x{state['dc']:08x}\n")

    monkeypatch.setattr(ps, "_run", fake_run)
    out = ps.set_power_timeout("display", 30)
    assert out["verified"] and out["current_minutes"] == {"plugged_in": 30, "on_battery": 30}
    assert ["/change", "monitor-timeout-ac", "30"] in calls
    assert "30 minutes" in out["message"]
    assert not ps.set_power_timeout("screen", -5)["verified"]
    assert "Screen turns off after 30 minutes" in ps.get_power_timeouts()["summary"]


def test_power_timeout_reports_mismatch(monkeypatch):
    import power_settings as ps
    monkeypatch.setattr(ps, "_run", lambda args: "" if args[0] == "/change" else
                        "Current AC Power Setting Index: 0x00000258\nCurrent DC Power Setting Index: 0x00000258\n")
    out = ps.set_power_timeout("screen", 30)
    assert not out["verified"]


def test_power_tool_is_registered():
    from agent import catalog
    spec = catalog.get("power.set_timeout")
    assert spec is not None and spec.verification == "readback"


def test_groq_stt_filters_hallucinations_and_parks(monkeypatch):
    import stt_groq

    class R:
        def __init__(self, code, text=""):
            self.status_code, self._text = code, text
        def json(self):
            return {"text": self._text}

    monkeypatch.setenv("GROQ_API_KEY", "x")
    monkeypatch.setattr(stt_groq, "_parked_until", 0.0)
    import requests
    monkeypatch.setattr(requests, "post", lambda *a, **k: R(200, " Thank you."))
    assert stt_groq.transcribe_wav_bytes(b"") == ""
    monkeypatch.setattr(requests, "post", lambda *a, **k: R(200, " Open Spotify."))
    assert stt_groq.transcribe_wav_bytes(b"") == "open spotify."
    monkeypatch.setattr(requests, "post", lambda *a, **k: R(503))
    assert stt_groq.transcribe_wav_bytes(b"") is None
    assert not stt_groq.available()  # parked after a failure


def test_self_knowledge_forbids_guessing_parameters():
    from prompts.loader import _self_knowledge
    text = _self_knowledge()
    assert "never guess" in text and "Gemini" in text


def test_fast_lane_strips_fake_done():
    import fast_lane

    class R:
        status_code = 200
        def json(self):
            return {"choices": [{"message": {"content": "I'm JARVIS, your local aide. Done."}}]}

    import os
    os.environ.setdefault("GROQ_API_KEY", "x")
    assert fast_lane.answer("who are you", post=lambda *a, **k: R()) == "I'm JARVIS, your local aide."


def test_routines_ignore_telegram_slash_and_chat(monkeypatch, tmp_path):
    import sqlite3, workflow_predictor as wp
    db = tmp_path / "m.db"
    c = sqlite3.connect(db)
    c.execute("create table memory_turns_v2 (text, created_at, role, deleted_at)")
    for day in range(1, 6):
        ts = f"2026-10-0{day}T01:00:00.000Z"
        for text in ("(via Telegram while the PC was off) /wake", "/restart", "how are you doing today",
                     "open spotify please"):
            c.execute("insert into memory_turns_v2 values (?,?, 'user', null)", (text, ts))
    c.commit(); c.close()
    monkeypatch.setattr(wp, "_DB_PATH", db)
    sigs = set(wp.analyze())
    assert sigs == {"open spotify"}


def test_direct_routing_skips_fast_lane_and_local_tiers(monkeypatch):
    import config, gemini_client as gc, router
    monkeypatch.setattr(config, "BRAIN_ROUTING", "direct", raising=False)
    monkeypatch.setattr(router, "try_local", lambda p: None)
    called = []
    monkeypatch.setattr(router, "try_local_model", lambda *a, **k: called.append("lane") or "lane answer")
    monkeypatch.setattr(gc, "_ask_locked", lambda p, **k: "gemini answer")
    assert gc.ask("explain why the sky is blue") == "gemini answer"
    assert called == []
    monkeypatch.setattr(config, "BRAIN_ROUTING", "smart")
    assert gc.ask("explain why the sky is blue") == "lane answer"


def test_computer_use_asks_before_messaging_goals():
    import computer_use as cu
    assert cu._OUTWARD_GOAL_RE.search("Click into the Claude chat input box and type a message saying hi")
    assert cu._OUTWARD_GOAL_RE.search("tell Claude what you told me")
    assert not cu._OUTWARD_GOAL_RE.search("open ChatGPT and scroll down")
    assert not cu._OUTWARD_GOAL_RE.search("open Spotify and play my liked songs")


def test_enter_after_typing_in_a_message_box_needs_confirmation():
    import computer_use as cu
    enter = {"action": "key", "keys": "enter"}
    assert cu._enter_submits(enter, "type", "Write your prompt to Claude")
    assert not cu._enter_submits(enter, "type", "Search Google or type a URL")
    assert not cu._enter_submits(enter, "click", "Write your prompt to Claude")


def test_resolver_finds_app_named_inside_a_phrase():
    from desktop.applications import ApplicationResolver
    r = ApplicationResolver()
    assert r.resolve("new tab on chrome right now").display_name == "Google Chrome"
    assert r.resolve("it on chrome dude").display_name == "Google Chrome"
    assert r.resolve("totally unknown thing") is None


def test_installed_apps_phrase_match(monkeypatch):
    from desktop import installed_apps
    monkeypatch.setattr(installed_apps, "catalog", lambda refresh=False: {"claude": ("Claude", "shell:AppsFolder\\\\x")})
    assert installed_apps.find("a new task on claude")[0] == "Claude"


def test_watchdog_decisions():
    import jarvis_watchdog as w
    assert w.decide(0, [], 100)[0] == "stop"
    assert w.decide(75, [], 100)[0] == "restart"
    assert w.decide(1, [99], 100) == ("restart", 10.0)
    assert w.decide(1, [90, 91, 92, 93, 94], 100)[0] == "give_up"


def test_local_whisper_decodes_without_pyav():
    import io, math, struct, wave
    import stt_whisper
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(48000)
        w.writeframes(b"".join(struct.pack("<hh", int(5000 * math.sin(i / 7)), 0) for i in range(48000)))
    audio = stt_whisper._wav_to_float32_16k(buf.getvalue())
    assert audio.dtype.name == "float32" and abs(audio.size - 16000) <= 1
    assert float(abs(audio).max()) <= 1.0


def test_browser_shortcut_urls():
    import browser_shortcuts as b
    assert b.build_url("YouTube", "lofi beats") == "https://www.youtube.com/results?search_query=lofi+beats"
    assert b.build_url("amazon.com", "1tb ssd") == "https://www.amazon.com/s?k=1tb+ssd"
    assert b.build_url("myspace", "x") is None
    assert b.search_site("myspace", "x")["status"] == "failed"


def test_search_fallback_parsers():
    import base64
    import webtools as w
    assert w._parse_ddg_lite('<a rel="nofollow" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fa.com%2Fx&rut=1" '
                             "class='result-link'>A</a>") == [("A", "https://a.com/x")]
    enc = base64.urlsafe_b64encode(b"https://b.com/y").decode().rstrip("=")
    html = f'<li class="b_algo"><h2><a href="https://www.bing.com/ck/a?!&amp;u=a1{enc}&amp;ntb=1">B</a></h2></li>'
    assert w._parse_bing(html) == [("B", "https://b.com/y")]


def test_search_falls_through_engines(monkeypatch):
    import requests
    import webtools as w

    class R:
        def __init__(self, text): self.text = text
        def raise_for_status(self): pass
    pages = {"bing": "challenge page", "html.duckduckgo": "nothing",
             "lite.duckduckgo": "<a rel=\"nofollow\" href=\"https://c.com/z\" class='result-link'>C</a>"}
    monkeypatch.setattr(requests, "get", lambda url, **k: R(next(v for key, v in pages.items() if key in url)))
    assert w._search_urls("q") == [("C", "https://c.com/z")]
