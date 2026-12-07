from __future__ import annotations

import asyncio
import json
import time

import pytest

from agentos import Config, Kernel, KernelError
from agentos.agent import repair_history
from agentos.models import ModelError, ModelResponse

from conftest import RouterModel, resp, tc, wait_for


async def test_simple_finish(make_kernel):
    k = make_kernel(RouterModel({"hello": [resp(tc("finish", result="hi there"))]}))
    async with k:
        proc = await k.run("say hello", profile="general", timeout=5)
    assert proc["state"] == "done"
    assert proc["result"] == "hi there"
    assert proc["steps"] == 1


async def test_text_only_reply_is_final(make_kernel):
    k = make_kernel(RouterModel({"q": [ModelResponse(text="plain answer")]}))
    async with k:
        proc = await k.run("q", profile="general", timeout=5)
    assert proc["state"] == "done" and proc["result"] == "plain answer"


async def test_file_tools_and_transcript(make_kernel):
    def check_read(messages):
        assert messages[-1]["content"] == "content!"
        return resp(tc("finish", result="read ok"))

    k = make_kernel(RouterModel({"files": [
        resp(tc("write_file", path="notes/a.md", content="content!")),
        resp(tc("read_file", path="notes/a.md")),
        check_read,
    ]}))
    async with k:
        proc = await k.run("files", profile="general", timeout=5)
    assert proc["result"] == "read ok"
    assert (k.workspace.root / "notes" / "a.md").read_text() == "content!"
    full = k.get(proc["pid"], with_messages=True)
    assert [m["role"] for m in full["messages"]] == ["user", "assistant", "tool", "assistant", "tool", "assistant", "tool"]


async def test_permission_denied_for_profile(make_kernel):
    seen = {}

    def after(messages):
        seen["out"] = messages[-1]["content"]
        return resp(tc("finish", result="ok"))

    k = make_kernel(RouterModel({"shell": [resp(tc("claude_code", task="hack")), after]}))
    async with k:
        await k.run("shell", profile="general", timeout=5)
    assert "permission denied" in seen["out"]
    assert any(e["kind"] == "denied" for e in k.logs())


async def test_bad_arguments_are_reported(make_kernel):
    seen = {}

    def after(messages):
        seen["out"] = messages[-1]["content"]
        return resp(tc("finish", result="ok"))

    k = make_kernel(RouterModel({"bad": [resp(tc("read_file", nope="x")), after]}))
    async with k:
        await k.run("bad", profile="general", timeout=5)
    assert seen["out"].startswith("error: missing required argument 'path'")


@pytest.mark.parametrize("approve", [True, False])
async def test_approval_handler(make_kernel, approve):
    seen = {}

    def after(messages):
        seen["out"] = messages[-1]["content"]
        return resp(tc("finish", result="ok"))

    async def handler(info):
        seen["asked"] = info["tool"]
        return approve

    k = make_kernel(RouterModel({"run": [resp(tc("run_shell", command="echo agentos-ok")), after]}),
                    approval_handler=handler)
    async with k:
        await k.run("run it", profile="coder", timeout=10)
    assert seen["asked"] == "run_shell"
    if approve:
        assert "agentos-ok" in json.loads(seen["out"])["stdout"]
    else:
        assert "denied" in seen["out"]


async def test_approval_via_decide_and_slot_release(make_kernel, config):
    """A process waiting for approval must not hold a scheduler slot."""
    config.max_concurrent = 1
    k = make_kernel(RouterModel({
        "needs": [resp(tc("run_shell", command="echo yes")), resp(tc("finish", result="approved run"))],
        "other": [resp(tc("finish", result="other done"))],
    }), config=config)
    async with k:
        p1 = k.spawn("needs approval", "coder")
        await wait_for(lambda: len(k.pending_approvals()) == 1)
        assert k.get(p1)["state"] == "waiting"
        # With 1 slot, this only finishes if p1 released its slot while waiting.
        other = await k.wait(k.spawn("other", "general"), timeout=5)
        assert other["state"] == "done"
        assert k.decide(k.pending_approvals()[0]["id"], True)
        proc = await k.wait(p1, timeout=5)
    assert proc["result"] == "approved run"


async def test_auto_approve(make_kernel, config):
    config.auto_approve = {"run_shell"}
    k = make_kernel(RouterModel({"go": [resp(tc("run_shell", command="echo auto")),
                                        resp(tc("finish", result="ok"))]}), config=config)
    async with k:
        proc = await k.run("go", profile="coder", timeout=5)
    assert proc["state"] == "done"
    assert not any(e["kind"] == "approval_requested" for e in k.logs())


async def test_orchestrator_spawns_and_waits_without_deadlock(make_kernel, config):
    config.max_concurrent = 1  # parent waiting must yield its slot to the child
    def summarize(messages):
        child = json.loads(messages[-1]["content"])
        return resp(tc("finish", result=f"child said: {child['result']}"))

    k = make_kernel(RouterModel({
        "PARENT": [resp(tc("spawn_agent", goal="CHILD task", profile="researcher")), summarize],
        "CHILD": [resp(tc("finish", result="42"))],
    }), config=config)
    async with k:
        proc = await k.run("PARENT goal", timeout=5)
    assert proc["state"] == "done"
    assert proc["result"] == "child said: 42"
    child = k.ps(parent=proc["pid"])[0]
    assert child["depth"] == 1 and child["profile"] == "researcher"


async def test_parallel_children(make_kernel, config):
    config.max_concurrent = 3
    state = {}

    def spawn_two(messages):
        return resp(tc("spawn_agent", "a", goal="KID one", wait=False), tc("spawn_agent", "b", goal="KID two", wait=False))

    def wait_both(messages):
        pids = [json.loads(m["content"])["pid"] for m in messages if m["role"] == "tool"][:2]
        state["pids"] = pids
        return resp(*(tc("wait_agent", f"w{p}", pid=p, timeout=5) for p in pids))

    def done(messages):
        results = [json.loads(m["content"])["result"] for m in messages[-2:]]
        return resp(tc("finish", result="+".join(sorted(results))))

    k = make_kernel(RouterModel({
        "BOSS": [spawn_two, wait_both, done],
        "KID": [lambda m: resp(tc("finish", result=m[0]["content"].split("\n")[1].split()[-1]))],
    }), config=config)
    async with k:
        proc = await k.run("BOSS", timeout=5)
    assert proc["result"] == "one+two"
    assert {c["pid"] for c in k.ps(parent=proc["pid"])} == set(state["pids"])


async def test_kill_cascades(make_kernel):
    gate = asyncio.Event()

    async def slow(messages):
        return resp(tc("spawn_agent", goal="SLOWKID", profile="general"))

    class Model(RouterModel):
        async def complete(self, system, messages, tools):
            if "SLOWKID" in messages[0]["content"]:
                await gate.wait()
            return await super().complete(system, messages, tools)

    k = make_kernel(Model({"TOP": [resp(tc("spawn_agent", goal="SLOWKID", profile="general"))]}))
    async with k:
        top = k.spawn("TOP", "orchestrator")
        await wait_for(lambda: len(k.ps(parent=top)) == 1 and k.ps(parent=top)[0]["state"] == "running")
        kid = k.ps(parent=top)[0]["pid"]
        assert k.kill(top)
        await wait_for(lambda: not k.scheduler.tasks)
    assert k.get(top)["state"] == "killed"
    assert k.get(kid)["state"] == "killed"
    assert k.kill(top) is False


async def test_limits(make_kernel, config):
    config.max_depth = 1
    config.max_processes = 2
    k = make_kernel(RouterModel({}))
    a = k.spawn("a", "general")
    b = k.spawn("b", "general", parent=a)
    with pytest.raises(KernelError, match="process limit"):
        k.spawn("c", "general")
    k.kill(b)
    with pytest.raises(KernelError, match="depth"):
        k.spawn("d", "general", parent=b)
    with pytest.raises(KernelError, match="unknown profile"):
        k.spawn("e", "nope")
    with pytest.raises(KernelError, match="empty"):
        k.spawn("   ", "general")


async def test_step_limit(make_kernel, config):
    config.max_steps = 3
    k = make_kernel(RouterModel({"loop": [resp(tc("get_time"))]}))
    async with k:
        proc = await k.run("loop", profile="general", timeout=5)
    assert proc["state"] == "failed" and "step limit" in proc["error"]


async def test_model_retry_then_success(make_kernel):
    class Flaky:
        name = "flaky"
        n = 0

        async def complete(self, system, messages, tools):
            self.n += 1
            if self.n < 3:
                raise ModelError("429 RESOURCE_EXHAUSTED", retryable=True)
            return resp(tc("finish", result="finally"))

    m = Flaky()
    k = make_kernel(m)
    async with k:
        proc = await k.run("x", profile="general", timeout=5)
    assert proc["result"] == "finally" and m.n == 3
    assert sum(e["kind"] == "model_error" for e in k.logs()) == 2


async def test_model_fatal_error(make_kernel):
    class Broken:
        name = "broken"

        async def complete(self, system, messages, tools):
            raise ModelError("bad key", retryable=False)

    k = make_kernel(Broken())
    async with k:
        proc = await k.run("x", profile="general", timeout=5)
    assert proc["state"] == "failed" and "bad key" in proc["error"]


async def test_tool_crash_does_not_kill_agent(make_kernel):
    seen = {}

    def boom(ctx):
        raise RuntimeError("kaboom")

    def after(messages):
        seen["out"] = messages[-1]["content"]
        return resp(tc("finish", result="survived"))

    k = make_kernel(RouterModel({"crash": [resp(tc("boom")), after]}))
    k.tools.tool(name="boom")(boom)
    k.profiles["general"].tools.append("boom")
    async with k:
        proc = await k.run("crash", profile="general", timeout=5)
    assert proc["result"] == "survived"
    assert seen["out"] == "error: RuntimeError: kaboom"


async def test_resume_after_restart(config):
    # First "boot": a process was mid-flight (assistant asked for a tool, result never recorded).
    k1 = Kernel(config, model_factory=lambda s: RouterModel({}))
    pid = k1.spawn("resume me", "general")
    msgs = [{"role": "user", "content": "Goal:\nresume me"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "x1", "name": "get_time", "args": {}, "meta": {}}]}]
    k1._update(pid, state="running")
    k1._save(pid, msgs, 1)
    k1.db.close()

    seen = {}

    def finish(messages):
        seen["last"] = messages[-1]
        return resp(tc("finish", result="resumed"))

    k2 = Kernel(config, model_factory=lambda s: RouterModel({"resume": [finish]}))
    async with k2:
        proc = await k2.wait(pid, timeout=5)
    assert proc["state"] == "done" and proc["result"] == "resumed"
    assert seen["last"]["role"] == "tool" and "interrupted" in seen["last"]["content"]
    assert any(e["kind"] == "resume" for e in k2.logs(pid=pid))


def test_repair_history_noop_when_complete():
    msgs = [{"role": "user", "content": "g"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "a", "name": "t", "args": {}}]},
            {"role": "tool", "tool_call_id": "a", "name": "t", "content": "ok"}]
    repair_history(msgs)
    assert len(msgs) == 3


async def test_timers(make_kernel):
    k = make_kernel(RouterModel({"tick": [resp(tc("finish", result="tock"))]}))
    tid = k.add_timer("t", "tick", interval=60, profile="general", delay=0)
    once = k.add_timer("o", "tick once", interval=0, profile="general", once=True, delay=0)
    spawned = k.fire_due_timers(now=time.time() + 1)
    assert len(spawned) == 2
    assert k.fire_due_timers(now=time.time() + 2) == []  # repeating one rescheduled +60s, once disabled
    assert {t["id"]: t["enabled"] for t in k.timers()} == {tid: 1, once: 0}
    async with k:
        for pid in spawned:
            assert (await k.wait(pid, timeout=5))["result"] == "tock"
    assert k.remove_timer(tid)


async def test_memory_in_goal(make_kernel):
    seen = {}

    def check(messages):
        seen["goal"] = messages[0]["content"]
        return resp(tc("finish", result="ok"))

    k = make_kernel(RouterModel({"valorant": [check]}))
    k.memory.remember("Yash mains Sova in Valorant", tags="gaming")
    async with k:
        await k.run("plan valorant practice", profile="general", timeout=5)
    assert "Sova" in seen["goal"]


async def test_stats_and_logs(make_kernel):
    k = make_kernel(RouterModel({"s": [resp(tc("finish", result="ok"))]}))
    async with k:
        await k.run("s", profile="general", timeout=5)
        st = k.stats()
    assert st["processes"]["done"] == 1
    kinds = [e["kind"] for e in k.logs()]
    assert kinds[0] == "boot" and "spawn" in kinds and "exit" in kinds
