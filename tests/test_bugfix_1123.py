"""Fixes from the 2026-11-19..23 log review."""


def test_bot_token_never_reaches_the_log():
    import logging_config
    line = "send failed: https://api.telegram.org/bot1234567:not-a-real-token-used-in-tests/sendMessage"
    out = logging_config.redact(line)
    assert "not-a-real-token" not in out and "bot<telegram-token>" in out
    assert "AIza" not in logging_config.redact("?key=AIzaSyA1234567890abcdefghijk")


def test_claude_headline_keeps_the_start_and_verdict():
    import claude_worker
    msg = "## Summary\nI added /livevideo: 30 s MP4 clips. Tests pass.\n\nReview: APPROVE -- clean"
    h = claude_worker._headline(msg)
    assert h.startswith("I added /livevideo") and "Review: APPROVE" in h


def test_unchecked_status_and_progress_claims_are_corrected():
    from agent.truthfulness import enforce
    from agent.ledger import ExecutionLedger
    for text in ("Active and verified, sir.", "Delegating that to Claude Code now, sir.",
                 "Researching streaming live video over Telegram.", "Still pushing through it, sir."):
        assert enforce(text, ExecutionLedger()).text != text, text
    for text in ("Building materials are expensive.", "Whenever you're ready.", "Afternoon, sir."):
        assert enforce(text, ExecutionLedger()).text == text, text


def test_live_command_is_video():
    from unittest import mock
    import telegram_channel as tg
    with mock.patch.object(tg, "start_live_video", return_value="v") as video, \
         mock.patch.object(tg, "start_live", return_value="l") as photo, \
         mock.patch.object(tg, "send"):
        tg.handle_update({"update_id": 1, "message": {"chat": {"id": 42}, "text": "/live"}}, mock.Mock())
    assert video.called or photo.called is False


def test_retired_free_model_is_replaced(tmp_path, monkeypatch):
    import free_brain as fb
    monkeypatch.setattr(fb, "_REPLACEMENTS_FILE", tmp_path / "m.json")
    monkeypatch.setenv("NVIDIA_API_KEY", "x")
    monkeypatch.setenv("NVIDIA_MODEL", "moonshotai/kimi-k2.6")

    class R:
        def json(self):
            return {"data": [{"id": "moonshotai/kimi-k2.6"}, {"id": "nvidia/nv-embedqa-e5-v5"},
                             {"id": "deepseek-ai/deepseek-v4-pro"}]}
    import requests
    monkeypatch.setattr(requests, "get", lambda *a, **k: R())
    monkeypatch.setattr(fb, "_answers", lambda provider, model: True)
    nvidia = next(p for p in fb.chain() if p.name == "nvidia")
    fb._find_replacement(nvidia)
    nvidia = next(p for p in fb.chain() if p.name == "nvidia")
    assert nvidia.model == "deepseek-ai/deepseek-v4-pro"
    fb.reset_cooldowns()


def test_replacement_skips_models_that_dont_answer(tmp_path, monkeypatch):
    import free_brain as fb
    monkeypatch.setattr(fb, "_REPLACEMENTS_FILE", tmp_path / "m.json")
    monkeypatch.setenv("NVIDIA_API_KEY", "x")
    monkeypatch.setenv("NVIDIA_MODEL", "moonshotai/kimi-k2.6")

    class R:
        def json(self):
            return {"data": [{"id": i} for i in ("moonshotai/kimi-k3.1-pro", "bigcode/starcoder2-15b",
                                                  "fastino/gliner2-pii", "qwen/qwen3-235b-instruct")]}
    import requests
    monkeypatch.setattr(requests, "get", lambda *a, **k: R())
    monkeypatch.setattr(fb, "_answers", lambda provider, model: model.startswith("qwen"))
    fb._find_replacement(next(p for p in fb.chain() if p.name == "nvidia"))
    assert next(p for p in fb.chain() if p.name == "nvidia").model == "qwen/qwen3-235b-instruct"
    fb.reset_cooldowns()


def test_open_url_on_chrome_strips_the_browser_name():
    from planner.intent_router import route_intent, IntentKind
    r = route_intent("Open jbssecurities.com on chrome")
    assert r is not None and r.kind is IntentKind.URL_OPEN and "chrome" not in r.arguments["url"]


def test_other_peoples_conversations_end_the_session():
    import re
    src = open("main.py", encoding="utf-8").read()
    ns = {"re": re}
    exec(src[src.index("_ENGLISH_HINTS = set("):src.index("def _run_live_session")], ns)
    nfm = ns["_not_for_me"]
    for t in ("Yo me voy a ir a pasar el fin de semana a Benidorm.", "Bahar reason bata.",
              "मुझे थोड़ी देर बात करनी है।"):
        assert nfm(t), t
    for t in ("open chrome please", "no I meant chrome", "set a timer for five minutes", "Hey Jarvis abre chrome"):
        assert not nfm(t), t
