from __future__ import annotations

import asyncio
import base64
import sys

import pytest
from fastapi.testclient import TestClient

from agentos import Config, Kernel
from agentos.api import create_app
from agentos.builtin_tools import html_to_text
from agentos.db import DB
from agentos.memory import MemoryStore, trim_context
from agentos.models import make_model
from agentos.models.openai_compat import OpenAICompatModel
from agentos.profiles import load_profiles
from agentos.sandbox import Workspace, run_command
from agentos.tools import ToolRegistry, schema_from_signature

from conftest import RouterModel, resp, tc


# ----------------------------------------------------------------- memory
def test_memory_search_and_forget():
    m = MemoryStore(DB(":memory:"))
    a = m.remember("JARVIS uses Gemini as the orchestrator", "jarvis")
    m.remember("The Accord needs an oil change", "car")
    hits = m.recall("which model does jarvis use?")
    assert hits[0]["id"] == a
    assert m.recall('weird "query" with * (symbols) AND OR') is not None  # FTS syntax is escaped
    assert m.recall("") and len(m.recent(1)) == 1
    assert m.forget(a) and not m.forget(a)


def test_trim_context_keeps_goal_and_pairs():
    msgs = [{"role": "user", "content": "GOAL"}]
    for i in range(50):
        msgs.append({"role": "assistant", "content": "x" * 100, "tool_calls": [{"id": str(i), "name": "t", "args": {}}]})
        msgs.append({"role": "tool", "tool_call_id": str(i), "name": "t", "content": "y" * 100})
    out = trim_context(msgs, 2000)
    assert out[0]["content"].startswith("GOAL") and "trimmed" in out[0]["content"]
    assert out[1]["role"] == "assistant"
    assert out[-1] == msgs[-1]
    assert trim_context(msgs[:3], 10_000) == msgs[:3]


# ----------------------------------------------------------------- sandbox
def test_workspace_jail(tmp_path):
    ws = Workspace(tmp_path / "ws")
    ws.write("a/b.txt", "hi")
    assert ws.read("a/b.txt") == "hi"
    assert "a/b.txt" in ws.list()
    for bad in ("../x", "/etc/passwd", "a/../../x"):
        with pytest.raises(PermissionError):
            ws.resolve(bad)


async def test_run_command_ok_and_timeout(tmp_path):
    r = await run_command("echo hello", tmp_path, timeout=10)
    assert r["exit_code"] == 0 and "hello" in r["stdout"] and not r["timed_out"]
    if sys.platform != "win32":
        r = await run_command("sleep 30 & sleep 30", tmp_path, timeout=0.5)
        assert r["timed_out"]


async def test_run_command_hides_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret")
    r = await run_command("env", tmp_path, timeout=10)
    assert "super-secret" not in r["stdout"]


# ----------------------------------------------------------------- tools / profiles
def test_schema_from_signature():
    def f(ctx, name: str, count: int = 3, ratio: float = 1.0, flag: bool = False, items: list[str] | None = None):
        """doc"""
    s = schema_from_signature(f)
    assert s["required"] == ["name"]
    assert [s["properties"][k]["type"] for k in ("name", "count", "ratio", "flag", "items")] == \
        ["string", "integer", "number", "boolean", "array"]


def test_registry_validate():
    reg = ToolRegistry()

    @reg.tool()
    def greet(ctx, who: str):
        """Say hi."""
        return f"hi {who}"

    assert reg.validate("greet", {"who": "x"}) is None
    assert "missing" in reg.validate("greet", {})
    assert "unexpected" in reg.validate("greet", {"who": "x", "extra": 1})
    assert "unknown" in reg.validate("nope", {})
    assert reg.schemas(["greet"])[0]["description"] == "Say hi."


def test_every_profile_tool_exists(tmp_path):
    k = Kernel(Config(home=tmp_path), model_factory=lambda s: RouterModel({}))
    for p in k.profiles.values():
        missing = [t for t in p.tools if k.tools.get(t) is None]
        assert not missing, (p.name, missing)


def test_profiles_json_override(tmp_path):
    f = tmp_path / "profiles.json"
    f.write_text('{"jarvis": {"description": "my assistant", "tools": ["recall"], "instructions": "Be {brief}."},'
                 ' "coder": {"model": "ollama/qwen2.5-coder"}}')
    ps = load_profiles(f)
    assert ps["jarvis"].tools == ["recall", "finish"]
    assert ps["coder"].model == "ollama/qwen2.5-coder" and "run_shell" in ps["coder"].tools
    assert "Be {brief}." in ps["jarvis"].system_prompt(1, ps)  # braces in custom text are safe


def test_html_to_text():
    assert html_to_text("<html><head><title>x</title></head><body><script>bad()</script><p>Hello &amp; bye</p></body></html>") == "Hello & bye"


# ----------------------------------------------------------------- model adapters (no network)
def test_gemini_message_conversion(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    m = make_model("gemini/gemini-2.5-flash")
    sig = base64.b64encode(b"sig-bytes").decode()
    contents = m._contents([
        {"role": "user", "content": "goal"},
        {"role": "assistant", "content": "thinking", "tool_calls": [
            {"id": "1", "name": "a", "args": {"x": 1}, "meta": {"thought_signature": sig}},
            {"id": "2", "name": "b", "args": {}, "meta": {}}]},
        {"role": "tool", "tool_call_id": "1", "name": "a", "content": "r1"},
        {"role": "tool", "tool_call_id": "2", "name": "b", "content": "r2"},
        {"role": "user", "content": "nudge"},
    ])
    assert [c.role for c in contents] == ["user", "model", "user"]
    assert contents[1].parts[1].thought_signature == b"sig-bytes"
    assert len(contents[2].parts) == 3  # both tool results + the nudge merged into one user turn


def test_gemini_requires_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    with pytest.raises(Exception, match="GEMINI_API_KEY"):
        make_model("gemini/gemini-2.5-flash")


def test_openai_compat_conversion():
    out = OpenAICompatModel._messages("SYS", [
        {"role": "user", "content": "g"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "name": "a", "args": {"x": 1}}]},
        {"role": "tool", "tool_call_id": "1", "name": "a", "content": "r"},
    ])
    assert out[0] == {"role": "system", "content": "SYS"}
    assert out[2]["tool_calls"][0]["function"] == {"name": "a", "arguments": '{"x": 1}'}
    assert out[3] == {"role": "tool", "tool_call_id": "1", "content": "r"}
    assert make_model("ollama/llama3.1").base_url == "http://localhost:11434/v1"


# ----------------------------------------------------------------- HTTP API
def test_api_end_to_end(tmp_path):
    cfg = Config(home=tmp_path, requests_per_minute=0, api_token="s3cret")
    k = Kernel(cfg, model_factory=lambda s: RouterModel({"api": [resp(tc("write_file", path="out.txt", content="hey")),
                                                                  resp(tc("finish", result="api ok"))]}))
    with TestClient(create_app(k)) as c:
        assert c.get("/api/stats").status_code == 401
        h = {"Authorization": "Bearer s3cret"}
        assert "AgentOS" in c.get("/").text
        r = c.post("/api/run", json={"goal": "api test", "profile": "general"}, headers=h)
        assert r.status_code == 200 and r.json()["result"] == "api ok"
        pid = r.json()["pid"]
        detail = c.get(f"/api/processes/{pid}", headers=h).json()
        assert len(detail["messages"]) == 5
        assert c.get("/api/files", headers=h).json() == ["out.txt"]
        assert c.get("/api/files/read?path=../x", headers=h).status_code == 400
        assert c.post("/api/processes", json={"goal": "x", "profile": "bogus"}, headers=h).status_code == 400
        assert c.post("/api/memory", json={"content": "remember me"}, headers=h).status_code == 200
        assert c.get("/api/memory?q=remember", headers=h).json()[0]["content"] == "remember me"
        assert c.post("/api/timers", json={"name": "n", "goal": "g", "interval": 60}, headers=h).status_code == 200
        assert len(c.get("/api/timers", headers=h).json()) == 1
        assert c.post("/api/approvals/999", json={"approve": True}, headers=h).status_code == 404
        assert any(t["name"] == "run_shell" and t["risk"] == "approval" for t in c.get("/api/tools", headers=h).json())
        assert c.get("/api/logs", headers=h).json()
