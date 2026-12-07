from __future__ import annotations

import asyncio
import json

import pytest

from agentos import changeset
from agentos.kernel import Kernel

from conftest import RouterModel, resp, tc, wait_for

REVIEW = "Review these changes"


def approve(messages):
    return resp(tc("finish", result="APPROVE looks good"))


async def test_edit_and_search_tools(make_kernel):
    out = {}

    def grab(key, nxt):
        def step(messages):
            out[key] = messages[-1]["content"]
            return nxt
        return step

    k = make_kernel(RouterModel({"edit": [
        resp(tc("write_file", path="a.py", content="x = 1\ny = 1\n")),
        resp(tc("edit_file", path="a.py", old="= 1", new="= 2")),
        grab("ambiguous", resp(tc("edit_file", path="a.py", old="zzz", new="q"))),
        grab("missing", resp(tc("edit_file", path="a.py", old="= 1", new="= 3", replace_all=True))),
        grab("all", resp(tc("search_files", pattern="= 3"))),
        grab("search", resp(tc("finish", result="ok"))),
    ]}))
    async with k:
        await k.run("edit stuff", profile="general", timeout=5)
    assert "matches 2 places" in out["ambiguous"]
    assert "not found" in out["missing"]
    assert out["all"].startswith("edited a.py (2 replacements)")
    assert json.loads(out["search"]) == ["a.py:1: x = 3", "a.py:2: y = 3"]


async def test_isolated_coder_merges_after_approval(make_kernel):
    seen = {}

    def reviewer_reads(messages):
        # The reviewer sees the coder's private copy, including the new file.
        return resp(tc("read_file", path="app.py"))

    def reviewer_verdict(messages):
        seen["reviewer_saw"] = messages[-1]["content"]
        seen["diff_in_goal"] = "+print('hi')" in messages[0]["content"]
        return approve(messages)

    k = make_kernel(RouterModel({
        REVIEW: [reviewer_reads, reviewer_verdict],
        "build": [resp(tc("write_file", path="app.py", content="print('hi')\n")),
                  lambda m: (seen.__setitem__("shared_before", (k.workspace.root / "app.py").exists())
                             or resp(tc("finish", result="built it")))],
    }))
    async with k:
        proc = await k.run("build the app", profile="coder", timeout=5)
    assert seen["shared_before"] is False          # untouched until approved
    assert seen["reviewer_saw"] == "print('hi')\n"
    assert seen["diff_in_goal"]
    assert proc["state"] == "done"
    assert proc["result"].startswith("built it") and "Merged into the shared workspace: app.py" in proc["result"]
    assert (k.workspace.root / "app.py").read_text() == "print('hi')\n"
    assert not (k.config.sandboxes / str(proc["pid"])).exists()   # cleaned up
    reviewer = k.ps(parent=proc["pid"])[0]
    assert reviewer["profile"] == "reviewer" and reviewer["state"] == "done"


async def test_reject_then_fix_then_approve(make_kernel):
    feedback = {}
    verdicts = iter(["REJECT: 1. handle empty input", "APPROVE fixed"])

    def coder_fix(messages):
        feedback["text"] = messages[-1]["content"]
        return resp(tc("edit_file", path="f.py", old="pass", new="return []"))

    k = make_kernel(RouterModel({
        REVIEW: [lambda m: resp(tc("finish", result=next(verdicts)))],
        "func": [resp(tc("write_file", path="f.py", content="def f(x):\n    pass\n")),
                 resp(tc("finish", result="v1")),
                 coder_fix,
                 resp(tc("finish", result="v2"))],
    }))
    async with k:
        proc = await k.run("write func", profile="coder", timeout=5)
    assert "NOT accepted" in feedback["text"] and "handle empty input" in feedback["text"]
    assert proc["result"].startswith("v2")
    assert "return []" in (k.workspace.root / "f.py").read_text()
    reviews = [e for e in k.logs(pid=proc["pid"]) if e["kind"] == "review"]
    assert [r["data"]["approved"] for r in reviews] == [False, True]


async def test_review_rounds_exhausted_keeps_sandbox(make_kernel, config):
    config.max_review_rounds = 2
    k = make_kernel(RouterModel({
        REVIEW: [resp(tc("finish", result="REJECT: no"))],
        "stubborn": [resp(tc("write_file", path="s.txt", content="x")), resp(tc("finish", result="done?"))],
    }), config=config)
    async with k:
        proc = await k.run("stubborn task", profile="coder", timeout=5)
    assert proc["state"] == "done" and "NOT MERGED" in proc["result"]
    assert not (k.workspace.root / "s.txt").exists()
    assert (k.config.sandboxes / str(proc["pid"]) / "s.txt").exists()
    assert k.clean_sandboxes() == [proc["pid"]]
    assert not (k.config.sandboxes / str(proc["pid"])).exists()


async def test_conflict_is_not_overwritten(make_kernel):
    k = make_kernel(RouterModel({
        REVIEW: [approve],
        "conflict": [resp(tc("write_file", path="shared.txt", content="mine")),
                     resp(tc("write_file", path="new.txt", content="fresh")),
                     lambda m: ((k.workspace.root / "shared.txt").write_text("someone else")
                                and resp(tc("finish", result="done")))],
    }))
    k.workspace.write("shared.txt", "original")
    async with k:
        proc = await k.run("conflict test", profile="coder", timeout=5)
    assert "CONFLICTS" in proc["result"] and "shared.txt" in proc["result"]
    assert (k.workspace.root / "shared.txt").read_text() == "someone else"  # other agent's work kept
    assert (k.workspace.root / "new.txt").read_text() == "fresh"            # non-conflicting change merged


async def test_parallel_coders_do_not_clobber(make_kernel, config):
    config.max_concurrent = 4
    k = make_kernel(RouterModel({
        REVIEW: [approve],
        "ONE": [resp(tc("write_file", path="one.py", content="1")), resp(tc("finish", result="one"))],
        "TWO": [resp(tc("write_file", path="two.py", content="2")), resp(tc("finish", result="two"))],
    }), config=config)
    async with k:
        a, b = k.spawn("coder ONE", "coder"), k.spawn("coder TWO", "coder")
        ra, rb = await k.wait(a, timeout=5), await k.wait(b, timeout=5)
    assert ra["state"] == rb["state"] == "done"
    assert (k.workspace.root / "one.py").read_text() == "1"
    assert (k.workspace.root / "two.py").read_text() == "2"


async def test_no_changes_no_review(make_kernel):
    k = make_kernel(RouterModel({"look": [resp(tc("list_files")), resp(tc("finish", result="nothing to do"))]}))
    async with k:
        proc = await k.run("look around", profile="coder", timeout=5)
    assert proc["result"] == "nothing to do"
    assert k.ps(parent=proc["pid"]) == []


async def test_reviewer_bypasses_depth_limit(make_kernel, config):
    config.max_depth = 0
    k = make_kernel(RouterModel({
        REVIEW: [approve],
        "deep": [resp(tc("write_file", path="d.txt", content="d")), resp(tc("finish", result="ok"))],
    }), config=config)
    async with k:
        proc = await k.run("deep task", profile="coder", timeout=5)
    assert "Merged" in proc["result"]


async def test_docker_sandbox_skips_approval_and_never_falls_back(make_kernel, config, monkeypatch):
    config.docker_image = "python:3.12-slim"
    monkeypatch.setattr(Kernel, "docker_sandbox_active", property(lambda self: True))
    monkeypatch.setattr("agentos.sandbox.shutil.which", lambda name: None)  # Docker missing at run time
    seen = {}

    def after(messages):
        seen["out"] = json.loads(messages[-1]["content"])
        return resp(tc("finish", result="ok"))

    k = make_kernel(RouterModel({"dock": [resp(tc("run_shell", command="echo host")), after]}), config=config)
    async with k:
        await k.run("dock", profile="general", timeout=5)
    assert not any(e["kind"] == "approval_requested" for e in k.logs())
    assert "Docker is not installed" in seen["out"]["stderr"] and seen["out"]["stdout"] == ""


async def test_without_docker_shell_still_needs_approval(make_kernel, config):
    config.docker_image = ""
    asked = []

    async def handler(info):
        asked.append(info["tool"])
        return False

    k = make_kernel(RouterModel({"x": [resp(tc("run_shell", command="echo")), resp(tc("finish", result="ok"))]}),
                    config=config, approval_handler=handler)
    async with k:
        await k.run("x", profile="general", timeout=5)
    assert asked == ["run_shell"]


def test_changeset_binary_and_delete(tmp_path):
    shared, sandbox, base = tmp_path / "s", tmp_path / "b", tmp_path / "base.json"
    shared.mkdir()
    (shared / "keep.txt").write_text("k")
    (shared / "gone.txt").write_text("g")
    (shared / "img.bin").write_bytes(b"\0\1\2")
    (shared / "node_modules").mkdir()
    (shared / "node_modules" / "big.js").write_text("x")
    changeset.create_sandbox(shared, sandbox, base)
    assert not (sandbox / "node_modules").exists()
    (sandbox / "gone.txt").unlink()
    (sandbox / "img.bin").write_bytes(b"\0\x09")
    ch = changeset.compute_changes(changeset.load_base(base), sandbox)
    assert ch.deleted == ["gone.txt"] and ch.modified == ["img.bin"] and not ch.added
    assert "binary file changed" in changeset.unified_diff(shared, sandbox, ch)
    applied, conflicts = changeset.merge(shared, sandbox, changeset.load_base(base), ch)
    assert sorted(applied) == ["gone.txt", "img.bin"] and not conflicts
    assert not (shared / "gone.txt").exists() and (shared / "img.bin").read_bytes() == b"\0\x09"


def test_diff_api(tmp_path):
    from fastapi.testclient import TestClient
    from agentos import Config
    from agentos.api import create_app

    gate = {}

    class Pausing(RouterModel):
        async def complete(self, system, messages, tools):
            if sum(m["role"] == "assistant" for m in messages) == 1:
                gate["ready"] = True
                await asyncio.sleep(3600)
            return await super().complete(system, messages, tools)

    cfg = Config(home=tmp_path, requests_per_minute=0)
    k = Kernel(cfg, model_factory=lambda s: Pausing({"x": [resp(tc("write_file", path="n.py", content="a=1\n"))]}))
    with TestClient(create_app(k)) as c:
        pid = c.post("/api/processes", json={"goal": "x", "profile": "coder"}).json()["pid"]
        import time
        for _ in range(200):
            if gate.get("ready"):
                break
            time.sleep(0.02)
        d = c.get(f"/api/processes/{pid}/diff").json()
        assert d["isolated"] and d["summary"] == "added: n.py" and "+a=1" in d["diff"]
        assert c.post(f"/api/processes/{pid}/kill").json()["killed"]
        assert c.post("/api/sandboxes/clean").json()["cleaned"] == [pid]
        assert c.get("/api/processes/999/diff").status_code == 404
