"""App skills written/repaired by Claude Code (app_skills.py, claude_worker.py)."""
import json
import textwrap

import pytest

import app_skills
import claude_worker

GOOD = textwrap.dedent('''
    APP = "Demo"
    ACTIONS = {"ping": "say pong", "delete_all": "dangerous", "boom": "fails"}
    RISKY = {"delete_all"}
    def run(action, **params):
        if action == "boom":
            return {"ok": False, "message": "button moved"}
        return {"ok": True, "message": "pong " + params.get("x", "")}
    def self_test():
        return {"ok": True, "message": "fine"}
''')


@pytest.fixture
def apps(tmp_path, monkeypatch):
    monkeypatch.setattr(app_skills, "APPS_DIR", tmp_path)
    monkeypatch.setattr(app_skills, "REGISTRY", tmp_path / "registry.json")
    monkeypatch.setattr(claude_worker, "APPS_DIR", tmp_path)
    monkeypatch.setattr(app_skills, "_notify", lambda t: None)
    return tmp_path


def test_validate_and_approval_flow(apps):
    (apps / "demo.py").write_text(GOOD)
    assert app_skills.validate("demo")["ok"]
    app_skills._update("demo", app="Demo", status="pending", actions={"ping": "", "delete_all": "", "boom": ""},
                       risky=["delete_all"])
    assert app_skills.run_app_skill("Demo", "ping")["status"] == "failed"  # not approved yet
    assert app_skills.approve_skill("Demo")["status"] == "ok"
    out = app_skills.run_app_skill("Demo", "ping", json.dumps({"x": "1"}))
    assert out["verified"] and out["message"] == "pong 1"


def test_self_test_failure_blocks_skill(apps):
    (apps / "bad.py").write_text(GOOD.replace('"ok": True, "message": "fine"', '"ok": False, "message": "no app"'))
    assert not app_skills.validate("bad")["ok"]
    (apps / "broken.py").write_text("raise ImportError('nope')")
    assert "doesn't load" in app_skills.validate("broken")["message"]


def test_risky_action_asks_first(apps, monkeypatch):
    import sys, types
    monkeypatch.setitem(sys.modules, "voice", types.SimpleNamespace(confirm=lambda q: False))
    (apps / "demo.py").write_text(GOOD)
    app_skills._update("demo", app="Demo", status="active", actions={"delete_all": ""}, risky=["delete_all"])
    assert app_skills.run_app_skill("Demo", "delete_all")["status"] == "denied"


def test_repeated_failure_disables_and_requests_repair(apps, monkeypatch):
    (apps / "demo.py").write_text(GOOD)
    app_skills._update("demo", app="Demo", status="active", actions={"boom": ""}, risky=[])
    repairs = []
    monkeypatch.setattr(claude_worker, "available", lambda: True)
    monkeypatch.setattr(claude_worker, "busy", lambda: False)
    monkeypatch.setattr(app_skills, "_repair_job", lambda slug, err: repairs.append((slug, err)))
    app_skills.run_app_skill("Demo", "boom")
    out = app_skills.run_app_skill("Demo", "boom")
    import time; time.sleep(0.05)
    assert "switched it off" in out["message"]
    assert app_skills._load()["demo"]["status"] == "broken"
    assert repairs and "button moved" in repairs[0][1]


def test_learn_requires_claude_code(apps, monkeypatch):
    monkeypatch.setattr(claude_worker, "available", lambda: False)
    assert app_skills.learn_app("Spotify")["status"] == "failed"


def test_learned_skill_lands_as_pending(apps, monkeypatch):
    def fake_job(kind, task):
        assert "Spotify" in task and "self_test" in task
        (apps / "spotify.py").write_text(GOOD.replace('"Demo"', '"Spotify"'))
        return {"ok": True, "message": "built"}
    monkeypatch.setattr(claude_worker, "run_job", fake_job)
    app_skills._learn_job("Spotify", "")
    assert app_skills._load()["spotify"]["status"] == "pending"


def test_worker_reports_missing_claude(monkeypatch):
    monkeypatch.setattr(claude_worker, "executable", lambda: "")
    assert not claude_worker.run_job("x", "task")["ok"]
