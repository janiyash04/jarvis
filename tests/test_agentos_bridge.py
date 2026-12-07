"""AgentOS under JARVIS (agent_os_bridge.py, 2026-11-23).

Hardware- and network-free: agents think with scripted models, JARVIS tools
run through a recording gateway, Claude Code is faked. What is pinned:

* only read-only, no-confirmation catalogue tools ever reach an agent, and
  they run through the ToolGateway (never called directly);
* a finished job is announced; a risky action waits for agents.approve;
* the emergency stop kills every agent;
* the brain walks JARVIS's free ladder (Gemini first, then free providers)
  and reports failures back so the shared cooldowns stay right;
* claude_code goes through claude_worker.run_job inside the coder's private copy;
* jobs survive a restart.
"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import agent_os_bridge as bridge
from agent import catalog
from agent.ledger import ActionState, SideEffect
from agentos import Config
from agentos.models import ModelError, ModelResponse, ToolCall

REVIEW = "Review these changes"


def call(name, _id=None, **args):
    return ModelResponse(tool_calls=[ToolCall(id=_id or f"{name}-{len(args)}", name=name, args=args)])


class Script:
    """Scripted brain: picks a script by a word in the goal, steps by turn number."""

    name = "script"

    def __init__(self, routes):
        self.routes = routes

    async def complete(self, system, messages, tools):
        goal = messages[0]["content"]
        turn = sum(1 for m in messages if m["role"] == "assistant")
        for key, steps in self.routes.items():
            if key in goal:
                step = steps[min(turn, len(steps) - 1)]
                if callable(step):
                    step = step(messages)
                if asyncio.iscoroutine(step):
                    step = await step
                return step
        return call("finish", result="no route")


class RecordingGateway:
    def __init__(self):
        self.calls = []

    def execute(self, tool_name, arguments, ledger, **_):
        self.calls.append((tool_name, dict(arguments)))
        record = ledger.start(tool_name, arguments)
        return ledger.finish(record, state=ActionState.SUCCEEDED_UNVERIFIED,
                             message=f"{tool_name} says hi", data={"hits": 3})


def wait_until(pred, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    raise AssertionError("condition not met in time")


class BridgeTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.said = []
        self.gateway = RecordingGateway()
        bridge.stop()

    def tearDown(self):
        bridge.stop()
        self.tmp.cleanup()

    def boot(self, model, **cfg):
        config = Config(home=Path(self.tmp.name) / "agentos_data", model="script", requests_per_minute=0,
                        approval_timeout=10, **cfg)
        return bridge.start(speaker=self.said.append, model=model, gateway=self.gateway,
                            config=config, dashboard=False)

    def job(self, pid):
        return bridge._kernel.get(pid)

    def wait_done(self, pid):
        wait_until(lambda: self.job(pid)["state"] in ("done", "failed", "killed"))
        return self.job(pid)


class CatalogueTests(unittest.TestCase):
    def test_agent_tools_are_in_the_catalogue(self):
        for name, attr in (("agents.start", "start_agents"), ("agents.status", "agents_status"),
                           ("agents.stop", "stop_agents"), ("agents.approve", "approve_agent_request")):
            spec = catalog.get(name)
            self.assertIsNotNone(spec, name)
            self.assertEqual((spec.module, spec.attribute), ("agent_os_bridge", attr))
        self.assertEqual(catalog.get("agents.start").permission, "sensitive")
        self.assertEqual(catalog.get("agents.approve").permission, "sensitive")

    def test_agents_only_get_read_only_tools(self):
        chosen = bridge.agent_safe_specs()
        self.assertTrue(chosen, "expected some read-only tools")
        for spec in chosen:
            self.assertIs(spec.side_effect, SideEffect.NONE, spec.name)
            self.assertFalse(spec.requires_confirmation, spec.name)
            self.assertIn(spec.permission, ("safe", "external"), spec.name)
            self.assertFalse(spec.name.startswith("agents."), spec.name)
        names = {s.name for s in chosen}
        self.assertEqual(names, set(bridge.DEFAULT_AGENT_TOOLS) & {s.name for s in catalog.all_specs()})
        for private_or_risky in ("email.search", "email.list", "calendar.list", "memory.search", "memory.recall_facts",
                                 "clipboard.read", "power.shutdown", "app.open", "coding.delegate", "computer.operate"):
            self.assertNotIn(private_or_risky, names)

    def test_owner_can_opt_in_more_reads_but_never_actions(self):
        with mock.patch.dict("os.environ", {"AGENTOS_JARVIS_TOOLS": "calendar.list, power.shutdown,app.open"}):
            names = {s.name for s in bridge.agent_safe_specs()}
        self.assertIn("calendar.list", names)
        self.assertNotIn("power.shutdown", names)
        self.assertNotIn("app.open", names)

    def test_tool_names_work_for_every_provider(self):
        for spec in bridge.agent_safe_specs():
            self.assertRegex(bridge.agent_tool_name(spec.name), r"^[a-zA-Z_][a-zA-Z0-9_]{0,63}$")


class RuntimeTests(BridgeTestCase):
    def test_job_uses_jarvis_tools_through_the_gateway_and_is_announced(self):
        def summarize(messages):
            out = json.loads(messages[-1]["content"])
            return call("finish", result=f"Found it. {out['message']} ({out['state']}).")

        self.boot(Script({"weather": [call("jarvis_web_search", query="chicago weather"), summarize]}))
        started = bridge.start_agents("check the weather in chicago")
        self.assertEqual(started["status"], "ok")
        proc = self.wait_done(started["pid"])
        self.assertEqual(proc["state"], "done")
        self.assertEqual(self.gateway.calls, [("web.search", {"query": "chicago weather"})])
        self.assertIn("web.search says hi", proc["result"])
        wait_until(lambda: any("is done" in s for s in self.said))
        self.assertIn(f"Agent job {started['pid']} is done: Found it.", self.said[-1])
        self.assertIn(f"Job {started['pid']} done", bridge.agents_status()["message"])
        self.assertIn("is done after", bridge.agents_status(started["pid"])["message"])

    def test_web_tools_prefer_jarvis_versions(self):
        self.boot(Script({}))
        researcher = bridge._kernel.profiles["researcher"].tools
        self.assertIn("jarvis_web_search", researcher)
        self.assertNotIn("web_search", researcher)
        self.assertNotIn("jarvis_web_search", bridge._kernel.profiles["reviewer"].tools)

    def test_risky_action_waits_for_the_owner(self):
        self.boot(Script({
            REVIEW: [call("finish", result="APPROVE fine")],
            "listing": [call("run_shell", command="echo from-agent"),
                        lambda m: call("finish", result="shell said " + json.loads(m[-1]["content"])["stdout"].strip())],
        }))
        pid = bridge.start_agents("make a listing", profile="coder")["pid"]
        wait_until(lambda: bridge._kernel.pending_approvals())
        request = bridge._kernel.pending_approvals()[0]
        self.assertEqual(self.job(pid)["state"], "waiting")
        wait_until(lambda: any(f"approve agent request {request['id']}" in s for s in self.said))
        self.assertIn(f"request {request['id']}", bridge.agents_status()["message"])
        self.assertEqual(bridge.approve_agent_request(request["id"], True)["status"], "ok")
        self.assertEqual(bridge.approve_agent_request(request["id"], True)["status"], "failed")  # already answered
        self.assertEqual(self.wait_done(pid)["result"], "shell said from-agent")

    def test_denied_action_is_not_run(self):
        self.boot(Script({"deny": [call("run_shell", command="echo nope"),
                                   lambda m: call("finish", result=m[-1]["content"])]}))
        pid = bridge.start_agents("deny this one", profile="general")["pid"]
        wait_until(lambda: bridge._kernel.pending_approvals())
        bridge.approve_agent_request(bridge._kernel.pending_approvals()[0]["id"], False)
        self.assertIn("denied", self.wait_done(pid)["result"])

    def test_emergency_stop_kills_every_agent(self):
        async def forever(messages):
            await asyncio.sleep(3600)

        self.boot(Script({"slow": [forever]}))
        a = bridge.start_agents("slow job one")["pid"]
        b = bridge.start_agents("slow job two")["pid"]
        wait_until(lambda: self.job(a)["state"] == "running" and self.job(b)["state"] == "running")
        from security.runtime import emergency_stop
        result = emergency_stop.trigger()
        self.assertIn("agents", result.stopped)
        self.assertEqual({self.job(a)["state"], self.job(b)["state"]}, {"killed"})
        self.assertEqual(bridge.stop_agents(0)["message"], "No agents were running.")

    def test_claude_code_runs_through_claude_worker_in_the_private_copy(self):
        import claude_worker
        seen = {}

        def fake_run_job(kind, text, *, timeout, cwd, allowed_tools, **_):
            seen.update(kind=kind, text=text, cwd=Path(cwd), tools=allowed_tools)
            (Path(cwd) / "tool.py").write_text("print('built')\n")
            return {"ok": True, "message": "Built tool.py and tested it."}

        with mock.patch.object(claude_worker, "available", return_value=True), \
                mock.patch.object(claude_worker, "run_job", side_effect=fake_run_job):
            self.boot(Script({
                REVIEW: [call("finish", result="APPROVE ok")],
                "tool": [call("claude_code", task="build tool.py"), call("finish", result="built")],
            }), auto_approve={"claude_code"})
            pid = bridge.start_agents("build a tool", profile="coder")["pid"]
            proc = self.wait_done(pid)
        self.assertEqual(seen["kind"], f"agentos_{pid}")
        self.assertIn("sandboxes", str(seen["cwd"]))
        self.assertEqual(seen["tools"], claude_worker.CODING_TOOLS)
        self.assertIn("build tool.py", seen["text"])
        self.assertIn("Merged into the shared workspace: tool.py", proc["result"])
        self.assertTrue((bridge._kernel.workspace.root / "tool.py").exists())

    def test_jobs_survive_a_restart(self):
        async def forever(messages):
            await asyncio.sleep(3600)

        self.boot(Script({"durable": [forever]}))
        pid = bridge.start_agents("durable job")["pid"]
        wait_until(lambda: self.job(pid)["state"] == "running")
        bridge.stop()
        self.assertEqual(bridge.agents_status()["message"], "The agent runtime isn't running; no agent jobs.")
        out = self.boot(Script({"durable": [call("finish", result="finished after restart")]}))
        self.assertIn("Resumed 1", out["message"])
        self.assertEqual(self.wait_done(pid)["result"], "finished after restart")

    def test_bad_input(self):
        self.boot(Script({}))
        self.assertEqual(bridge.start_agents("hi")["status"], "needs_user")
        self.assertEqual(bridge.start_agents("do the thing", profile="nope")["status"], "failed")
        self.assertEqual(bridge.agents_status(999)["status"], "failed")
        self.assertEqual(bridge.stop_agents(999)["status"], "failed")


class LadderTests(unittest.TestCase):
    def run_ladder(self, ladder):
        return asyncio.run(ladder.complete("sys", [{"role": "user", "content": "hi"}], []))

    def test_falls_from_gemini_to_free_providers_and_reports_failures(self):
        class Busy:
            async def complete(self, *a):
                raise ModelError("429 RESOURCE_EXHAUSTED")

        class Ok:
            async def complete(self, *a):
                return ModelResponse(text="from cerebras")

        noted_g, noted_f = [], []
        ladder = bridge.LadderModel(
            gemini_models=lambda: ["g-fast", "g-lite"], make_gemini=lambda name: Busy(),
            note_gemini_failure=lambda m, e: noted_g.append(m),
            free_models=lambda: [("groq/x", Busy()), ("cerebras/y", Ok())],
            note_free_failure=lambda p, e: noted_f.append(p))
        self.assertEqual(self.run_ladder(ladder).text, "from cerebras")
        self.assertEqual((noted_g, noted_f, ladder.last_used), (["g-fast", "g-lite"], ["groq"], "cerebras/y"))

    def test_no_models_configured_is_a_clear_error(self):
        ladder = bridge.LadderModel(gemini_models=lambda: [], free_models=lambda: [])
        with self.assertRaises(ModelError) as ctx:
            self.run_ladder(ladder)
        self.assertFalse(ctx.exception.retryable)
        self.assertIn("no Gemini key", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
