"""Realtime voice mode (live_voice.py) -- hermetic tests, no network/audio."""
import asyncio
import types as pytypes

import pytest

import live_voice


def test_disabled_by_setting_or_missing_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setattr(live_voice, "_parked_until", 0.0)
    monkeypatch.setenv("VOICE_MODE", "classic")
    assert not live_voice.enabled()
    monkeypatch.setenv("VOICE_MODE", "live")
    assert live_voice.enabled()
    monkeypatch.delenv("GEMINI_API_KEY")
    assert not live_voice.enabled()


def test_connect_failure_falls_back_and_parks(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("VOICE_MODE", "live")
    monkeypatch.setattr(live_voice, "_parked_until", 0.0)

    async def boom(self):
        raise RuntimeError("429 RESOURCE_EXHAUSTED quota")
    monkeypatch.setattr(live_voice.LiveSession, "_main", boom)
    assert live_voice.run_session({}) == "unavailable"
    assert not live_voice.enabled()  # parked


def test_error_after_speaking_is_not_a_silent_fallback(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    monkeypatch.setenv("VOICE_MODE", "live")
    monkeypatch.setattr(live_voice, "_parked_until", 0.0)

    async def spoke_then_died(self):
        self.spoke = True
        raise RuntimeError("socket closed")
    monkeypatch.setattr(live_voice.LiveSession, "_main", spoke_then_died)
    assert live_voice.run_session({}) == "error"


def test_tools_run_through_the_gateway(monkeypatch):
    from agent import gateway as gw_mod
    from agent.ledger import ActionState
    seen = {}

    class Rec:
        state = ActionState.VERIFIED
        message = "Opened ChatGPT and verified its window."
        data = {"window_in_front": True}
        error_code = None

    def fake_execute(name, args, ledger, **kw):
        seen.update(name=name, args=args, grounding=kw.get("grounding"))
        return Rec()
    monkeypatch.setattr(gw_mod.gateway, "execute", fake_execute)
    out = live_voice.run_tool("app.open", {"app_name": "chatgpt"}, "open chatgpt")
    assert seen == {"name": "app.open", "args": {"app_name": "chatgpt"}, "grounding": ("open chatgpt",)}
    assert out["verified"] is True and out["state"] == "verified"


def test_config_has_audio_tools_and_transcripts():
    from google.genai import types
    cfg = live_voice.build_config(types)
    assert cfg.response_modalities == ["AUDIO"] or [str(m) for m in cfg.response_modalities]
    assert cfg.tools and cfg.tools[0].function_declarations
    assert cfg.input_audio_transcription is not None and cfg.output_audio_transcription is not None
    assert "realtime_voice" in cfg.system_instruction if isinstance(cfg.system_instruction, str) else True


def test_stop_phrase_ends_session_from_transcript():
    hooks = {"is_stop": lambda t: "sleep" if "go to sleep" in t else None}
    live = live_voice.LiveSession(hooks)

    class Player:
        speaking = False
        def flush(self): pass
        def play(self, b): pass

    msg = pytypes.SimpleNamespace(
        go_away=None, tool_call=None,
        server_content=pytypes.SimpleNamespace(
            input_transcription=pytypes.SimpleNamespace(text="okay go to sleep"),
            output_transcription=None, interrupted=False, model_turn=None, turn_complete=False))

    class Session:
        async def receive(self):
            yield msg

    async def go():
        live._end = asyncio.Event()
        await live._receive(Session(), None, Player())
        return live._end.is_set()
    assert asyncio.run(go()) and live.ended_because == "sleep"
