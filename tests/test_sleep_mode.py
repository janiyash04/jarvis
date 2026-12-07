"""Nightly sleep review (sleep_mode.py, 2026-11-07)."""
import datetime

import sleep_mode as sm

LOG = """2026-11-06 20:01:00,000 [telegram] You: open chrome and a new tab
2026-11-06 20:01:02,000 [agent]   guard: Replaced unsupported 'open' claim (unsupported): no execution record
2026-11-06 20:05:00,000 [computer_use] starting: Open Spotify and play Liked Songs (max 25 steps)
2026-11-06 20:05:02,000 [computer_use] 1. click Liked Songs (confidence 0.95) -- open the playlist
2026-11-06 20:05:04,000 [computer_use] 2. click Play (confidence 0.9) -- start it
2026-11-06 20:05:09,000 [agent]   tool=computer.operate state=verified verified=True (9000ms)
2026-11-06 20:09:00,000 [computer_use] starting: Open Spotify and search lofi (max 25 steps)
2026-11-06 20:09:30,000 [agent]   tool=computer.operate state=failed verified=False (30000ms)
"""


def test_mistakes_keep_the_request():
    found = sm.mistakes(LOG.splitlines())
    assert any("open chrome and a new tab" in f and "guard: Replaced" in f for f in found)
    assert any("state=failed" in f for f in found)


def test_successful_runs_become_procedures():
    runs = sm.successful_runs(LOG.splitlines())
    assert runs == [{"goal": "Open Spotify and play Liked Songs", "steps": ["click Liked Songs", "click Play"]}]


def test_slow_apps_suggests_learning(monkeypatch):
    from desktop import installed_apps
    import app_skills
    monkeypatch.setattr(installed_apps, "catalog", lambda refresh=False: {"spotify": ("Spotify", "x")})
    monkeypatch.setattr(app_skills, "_load", lambda: {})
    assert sm.slow_apps(LOG.splitlines()) == ["Spotify"]
    monkeypatch.setattr(app_skills, "_load", lambda: {"spotify": {"app": "Spotify"}})
    assert sm.slow_apps(LOG.splitlines()) == []


def test_lessons_parsed_from_specialist(monkeypatch):
    import specialists
    monkeypatch.setattr(specialists, "ask", lambda *a, **k: (
        '{"lessons": [{"goal": "opening Chrome tabs", "lesson": "use url.open; check the window is in front"}]}', "x"))
    out = sm._lessons_from(["something failed"])
    assert out == [{"goal": "opening Chrome tabs", "lesson": "use url.open; check the window is in front"}]
    assert sm._lessons_from([]) == []


def test_due_only_at_night_idle_once_a_day():
    night = datetime.datetime(2026, 11, 7, 3, 0)
    assert sm.due(night, last="", idle_seconds=3600)
    assert not sm.due(night, last="2026-11-07", idle_seconds=3600)
    assert not sm.due(night, last="", idle_seconds=60)
    assert not sm.due(datetime.datetime(2026, 11, 7, 14, 0), last="", idle_seconds=3600)


def test_run_sleep_writes_report(monkeypatch, tmp_path):
    import sys, types
    fake_mind = types.SimpleNamespace(consolidate=lambda: "ok", remember_lesson=lambda g, l: None,
                                      _set_meta=lambda k, v: None)
    fake_memory = types.SimpleNamespace(remember_procedure=lambda n, s: None)
    monkeypatch.setitem(sys.modules, "mind", fake_mind)
    monkeypatch.setitem(sys.modules, "memory", fake_memory)
    monkeypatch.setattr(sm, "REPORT_DIR", tmp_path)
    monkeypatch.setattr(sm, "_since", lambda hours=24: LOG.splitlines())
    monkeypatch.setattr(sm, "_lessons_from", lambda m: [{"goal": "g", "lesson": "l"}])
    monkeypatch.setattr(sm, "slow_apps", lambda lines: ["Spotify"])
    out = sm.run_sleep()
    assert out["status"] == "ok" and "Spotify" in out["message"]
    assert (tmp_path / f"sleep-{datetime.date.today().isoformat()}.md").exists()
