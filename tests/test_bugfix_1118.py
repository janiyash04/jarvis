"""Fixes from the 2026-11-15..18 log review."""


def test_dashboard_close_phrases_from_the_log():
    from planner.intent import detect_dashboard_intent, DashboardIntent
    for text in ("Why is the dashboard up take it down", "Turn off dashboard jarvis",
                 "No i dont need dashboard", "Try close the dashboard"):
        assert detect_dashboard_intent(text) is DashboardIntent.MINIMIZE, text
    for text in ("show me the dashboard", "open dashboard", "bring the dashboard up"):
        assert detect_dashboard_intent(text) is DashboardIntent.SHOW, text
    assert detect_dashboard_intent("what's the weather") is None


def test_unlocked_claim_is_never_supported_even_after_power_lock():
    from agent.truthfulness import enforce
    from agent.ledger import ExecutionLedger, ActionState, SideEffect, SuccessContract
    ledger = ExecutionLedger()
    rec = ledger.start("power.lock", {}, side_effect=SideEffect.LOCAL_SYSTEM,
                       success_contract=SuccessContract.VERIFICATION_REQUIRED)
    ledger.finish(rec, state=ActionState.SUCCEEDED_UNVERIFIED, message="locked",
                  verification_performed=False, verification_passed=False)
    out = enforce("It's unlocked.", ledger).text
    assert "can't unlock" in out


def test_progress_talk_without_action_is_corrected():
    from agent.truthfulness import enforce
    from agent.ledger import ExecutionLedger
    for text in ("Turning it off, sir.", "Closing it completely.", "On it."):
        assert "haven't started" in enforce(text, ExecutionLedger()).text, text
    assert enforce("Turning point of the war was 1943.", ExecutionLedger()).text.startswith("Turning point")


def test_retired_groq_model_not_used(monkeypatch):
    import computer_use
    monkeypatch.delenv("COMPUTER_USE_TEXT_MODELS", raising=False)
    monkeypatch.setenv("GROQ_API_KEY", "test")
    models = " ".join(computer_use._text_models())
    assert "llama-3.3-70b" not in models and "gpt-oss-120b" in models


def test_crash_state_parses_event_timestamp():
    from datetime import datetime, timezone, timedelta
    from release.crash_recovery import _ended_by_shutdown
    started = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
    assert _ended_by_shutdown({"started_at": started}, datetime.now(timezone.utc) - timedelta(hours=1))
    assert not _ended_by_shutdown({"started_at": started}, datetime.now(timezone.utc) - timedelta(hours=9))
