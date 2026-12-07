"""Fixes from the 2026-11-14 log review (each test names the live incident)."""
import json
import time
from datetime import datetime, timedelta, timezone

import pytest


# -- router: a request ABOUT the briefing isn't a request FOR it ---------------
def test_router_doesnt_answer_requests_to_change_things(monkeypatch):
    import router
    import briefing
    monkeypatch.setattr(briefing, "get_daily_briefing", lambda: "BRIEFING")
    assert router.try_local("ask claude code to make jarvis's morning briefing shorter") is None
    assert router.try_local("make my morning briefing shorter") is None
    assert router.try_local("brief me") == "BRIEFING"
    assert router.try_local("what time is it in tokyo") is None
    assert router.try_local("what time is it").startswith("It's")


# -- planner: a described goal isn't an app name -------------------------------
def test_open_with_a_description_goes_to_the_brain():
    from planner.intent_router import route_intent, IntentKind
    r = route_intent("Open something so that the pc doesnt sleep")
    assert r is None or r.kind is not IntentKind.APP_OPEN
    r = route_intent("open chrome")
    assert r is not None and r.kind is IntentKind.APP_OPEN


# -- truthfulness: "On it." needs something actually started --------------------
def test_on_it_without_any_action_is_rewritten():
    from agent.truthfulness import enforce
    from agent.ledger import ExecutionLedger, ActionState, SideEffect, SuccessContract
    d = enforce("On it.", ExecutionLedger())
    assert "haven't started" in d.text
    ledger = ExecutionLedger()
    rec = ledger.start("coding.delegate", {}, side_effect=SideEffect.INTERNAL_STATE,
                       success_contract=SuccessContract.RETURN_VALUE)
    ledger.finish(rec, state=ActionState.SUCCEEDED_UNVERIFIED, message="started",
                  verification_performed=False, verification_passed=False)
    assert enforce("On it.", ledger).text == "On it."
    assert enforce("Ready when you are.", ExecutionLedger()).text == "Ready when you are."


# -- vitals: no nagging at night, cooldown survives restarts -------------------
@pytest.fixture
def vitals(tmp_path, monkeypatch):
    import vitals_monitor as vm
    monkeypatch.setattr(vm, "_STATE_FILE", tmp_path / "v.json")
    monkeypatch.setattr(vm, "_user_idle_seconds", lambda: 0.0)
    monkeypatch.setattr(vm, "_STARTED_AT", 0.0)
    return vm


def test_vitals_quiet_when_nobody_is_there(vitals, monkeypatch):
    said = []
    m = vitals._VitalsMonitor()
    m.set_speaker(said.append)
    monkeypatch.setattr(vitals, "_user_idle_seconds", lambda: 3600.0)
    m._warn("ram", "Memory's up", level=91)
    assert said == []


def test_vitals_ram_cooldown_survives_restart_but_worse_repeats(vitals):
    said = []
    m = vitals._VitalsMonitor()
    m.set_speaker(said.append)
    m._warn("ram", "91", level=91)
    m2 = vitals._VitalsMonitor()          # "restart"
    m2.set_speaker(said.append)
    m2._warn("ram", "92", level=92)
    assert said == ["91"]
    m2._last_said["ram"] -= 16 * 60       # 16 minutes later and clearly worse
    m2._warn("ram", "97", level=97)
    assert said == ["91", "97"]


# -- safe mode: a PC shutdown isn't a crash -------------------------------------
def test_shutdown_is_not_counted_as_a_crash(tmp_path):
    from release.crash_recovery import CrashRecoveryManager
    m = CrashRecoveryManager(tmp_path / "s.json", safe_mode_threshold=2)
    for _ in range(4):  # Jarvis started, then the PC shut down (never a clean exit)
        state = m.begin_launch(boot_time=datetime.now(timezone.utc) + timedelta(seconds=1))
    assert state.consecutive_crashes == 0 and not state.safe_mode
    # same boot as the last run -> it really did crash
    assert m.begin_launch(boot_time=datetime.now(timezone.utc) - timedelta(days=1)).consecutive_crashes == 1


# -- the spoken greeting skips grim headlines -----------------------------------
def test_briefing_headlines_skip_crime_and_abuse(monkeypatch):
    import briefing
    import feeds
    monkeypatch.setattr(feeds, "_fetch_headlines", lambda limit=10: [
        "Comedian sentenced to ten years for sexual assault",
        "Artemis launch window confirmed",
        "Man killed in stabbing",
        "Fed holds interest rates",
    ])
    text = briefing._headlines()
    assert "Artemis" in text and "Fed" in text
    assert "assault" not in text and "stabbing" not in text


# -- game mode: shorter Live sessions, stricter wake word, no briefing ----------
def test_game_mode_shortens_live_sessions(monkeypatch):
    import game_mode
    import live_voice
    monkeypatch.setattr(game_mode, "_active", True)
    assert live_voice.idle_seconds() <= 10
    monkeypatch.setattr(game_mode, "_active", False)
    assert live_voice.idle_seconds() >= 20
    assert "stay completely silent" in live_voice.system_instruction()


def test_memory_reading_doesnt_crash():
    import game_mode
    assert game_mode.jarvis_memory_mb() >= 0
