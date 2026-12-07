"""Claude Code coding jobs (claude_worker.delegate_coding & co)."""
import time
from pathlib import Path

import claude_worker as cw


def _wait(cond, secs=3.0):
    end = time.time() + secs
    while time.time() < end and not cond():
        time.sleep(0.02)
    return cond()


def test_not_installed(monkeypatch):
    monkeypatch.setattr(cw, "available", lambda: False)
    r = cw.delegate_coding("add a dark mode toggle", "jarvis")
    assert r["status"] == "failed" and "isn't installed" in r["message"]
    assert cw.coding_status()["installed"] is False


def test_needs_task_and_project(monkeypatch):
    monkeypatch.setattr(cw, "available", lambda: True)
    assert cw.delegate_coding("hi", "x")["status"] == "needs_user"
    assert "Which project" in cw.delegate_coding("add a dark mode toggle", "")["message"]
    assert "couldn't find" in cw.delegate_coding("add a dark mode toggle", "no-such-project-xyz")["message"]


def test_refuses_too_broad_folders(monkeypatch):
    monkeypatch.setattr(cw, "available", lambda: True)
    r = cw.delegate_coding("clean up everything", str(Path.home()))
    assert r["status"] == "needs_user" and "too broad" in r["message"]


def test_find_project_fuzzy(tmp_path, monkeypatch):
    (tmp_path / "dev" / "valorant-coaching-app").mkdir(parents=True)
    monkeypatch.setattr(cw.Path, "home", classmethod(lambda cls: tmp_path))
    assert cw.find_project(str(tmp_path / "dev" / "valorant-coaching-app")) == tmp_path / "dev" / "valorant-coaching-app"
    found = cw.find_project("valorant app") or cw.find_project("valorant coaching app")
    assert found is not None and found.name == "valorant-coaching-app"


def test_background_job_announces_and_records(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    said = []
    monkeypatch.setattr(cw, "available", lambda: True)
    monkeypatch.setattr(cw, "_announce", said.append)
    monkeypatch.setattr(cw, "TASKS_DIR", tmp_path / "tasks")

    def fake_run(kind, text, **kw):
        assert kw["cwd"] == proj and "Bash(git status" in kw["allowed_tools"] and "rm" not in kw["allowed_tools"]
        assert "Don't install packages" in text
        (proj / "app.py").write_text("print('dark mode')")
        return {"ok": True, "message": "Added a dark mode toggle in app.py.\nRun it to see."}
    monkeypatch.setattr(cw, "run_job", fake_run)
    r = cw.delegate_coding("add a dark mode toggle to the settings page", str(proj))
    assert r["status"] == "ok" and r["background"]
    assert _wait(lambda: said)
    assert "1 file(s) changed" in said[0] and "dark mode" in said[0]
    assert cw.coding_status()["history"][0]["files"] == ["app.py"]


def test_failed_job_is_reported(tmp_path, monkeypatch):
    proj = tmp_path / "proj2"
    proj.mkdir()
    said = []
    monkeypatch.setattr(cw, "available", lambda: True)
    monkeypatch.setattr(cw, "_announce", said.append)
    monkeypatch.setattr(cw, "run_job", lambda *a, **k: {"ok": False, "message": "rate limited"})
    cw.delegate_coding("write unit tests for the parser", str(proj))
    assert _wait(lambda: said)
    assert "couldn't finish" in said[0] and "rate limited" in said[0]


def test_cancel_when_idle():
    assert "isn't running" in cw.cancel_coding()["message"]


def test_busy_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(cw, "available", lambda: True)
    monkeypatch.setattr(cw, "busy", lambda: True)
    monkeypatch.setitem(cw._current, "kind", "learn_spotify")
    try:
        r = cw.delegate_coding("add a dark mode toggle", str(tmp_path))
        assert r["status"] == "failed" and "still working" in r["message"]
    finally:
        cw._current.clear()


def test_catalog_has_coding_tools():
    from agent import catalog
    names = {t.name for t in catalog.TOOLS} if hasattr(catalog, "TOOLS") else set(catalog._build_index()[0])
    assert {"coding.delegate", "coding.status", "coding.cancel", "coding.handoff"} <= names


# ---- dev team (planner / tester / reviewers from Everything Claude Code) ----
import json as _json
import re as _re


def test_dev_team_plugin_is_well_formed():
    team = cw.TEAM_DIR
    meta = _json.loads((team / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    assert meta["name"] == "jarvis-dev-team"
    assert (team / "LICENSE-ECC").read_text(encoding="utf-8").startswith("MIT License")
    names = set()
    for md in (team / "agents").glob("*.md"):
        head = md.read_text(encoding="utf-8").split("---")[1]
        names.add(_re.search(r"^name:\s*(\S+)", head, _re.M).group(1))
        assert _re.search(r"^model:\s*sonnet$", head, _re.M), md.name  # keep plan usage modest
    assert names == {"planner", "tdd-guide", "code-reviewer", "security-reviewer"}


def test_jobs_load_the_team(tmp_path, monkeypatch):
    seen = {}

    class FakeProc:
        returncode = 0

        def communicate(self, timeout=None):
            return ('{"result": "done", "is_error": false}', "")

    def fake_popen(cmd, **kw):
        seen["cmd"] = cmd
        return FakeProc()
    monkeypatch.setattr(cw, "executable", lambda: "claude")
    monkeypatch.setattr(cw.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(cw, "TASKS_DIR", tmp_path / "tasks")
    r = cw.run_job("t1", "do it", cwd=tmp_path, allowed_tools=cw.CODING_TOOLS)
    assert r["ok"]
    cmd = seen["cmd"]
    assert cmd[cmd.index("--plugin-dir") + 1] == str(cw.TEAM_DIR)
    assert "Agent" in cmd[cmd.index("--allowedTools") + 1]


def test_coding_task_tells_claude_to_use_the_team(tmp_path, monkeypatch):
    got = {}
    monkeypatch.setattr(cw, "_announce", lambda t: None)
    monkeypatch.setattr(cw, "run_job", lambda kind, text, **kw: got.update(text=text) or {"ok": True, "message": "ok"})
    cw._coding_job("add a feature please", tmp_path)
    for agent in ("planner", "tdd-guide", "code-reviewer", "security-reviewer"):
        assert agent in got["text"]


def test_review_is_read_only_and_reports_verdict(tmp_path, monkeypatch):
    proj = tmp_path / "proj"
    proj.mkdir()
    said, got = [], {}
    monkeypatch.setattr(cw, "available", lambda: True)
    monkeypatch.setattr(cw, "_announce", said.append)
    monkeypatch.setattr(cw, "ROOT", tmp_path)

    def fake_run(kind, text, **kw):
        got.update(tools=kw["allowed_tools"], text=text)
        return {"ok": True, "message": "Review: WARNING -- one HIGH issue\n[HIGH] app.py:3 ..."}
    monkeypatch.setattr(cw, "run_job", fake_run)
    r = cw.review_code(str(proj), "the login code")
    assert r["status"] == "ok"
    assert _wait(lambda: said)
    tools = got["tools"].split(",")
    assert not {"Write", "Edit", "MultiEdit"} & set(tools)
    assert "Do NOT edit" in got["text"] and "the login code" in got["text"]
    assert "Review: WARNING" in said[0]
    assert list((tmp_path / "handoffs" / "reviews").glob("proj-*.md"))


def test_personal_file_organizing_is_not_a_coding_job(monkeypatch):
    monkeypatch.setattr(cw, "available", lambda: True)
    r = cw.delegate_coding("organize my downloads folder into subfolders", "jarvis")
    assert r["status"] == "failed" and "not a coding job" in r["message"]
    assert not cw._personal_files_job("add a button that sorts the files list by date")


def test_runtime_files_are_not_reported_as_changes(tmp_path):
    (tmp_path / "app.py").write_text("x = 1")
    before = cw._snapshot(tmp_path)
    (tmp_path / "jarvis.log").write_text("noise")
    (tmp_path / "jarvis_memory.db").write_text("noise")
    (tmp_path / "jarvis_ui_layout.json").write_text("{}")
    (tmp_path / "__pycache__").mkdir()
    (tmp_path / "__pycache__" / "app.cpython-312.pyc").write_text("x")
    assert cw._changed_files(tmp_path, before) == []
    (tmp_path / "app.py").write_text("x = 22")
    (tmp_path / "new.py").write_text("y = 2")
    assert cw._changed_files(tmp_path, before) == ["app.py", "new.py"]
