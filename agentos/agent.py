"""The agent loop: think (model call) -> act (system calls) -> repeat, checkpointing every step."""
from __future__ import annotations

import asyncio
import logging
import traceback
from typing import TYPE_CHECKING, Any

from .memory import trim_context
from .models import ModelError, ModelResponse

if TYPE_CHECKING:
    from .kernel import Kernel

log = logging.getLogger("agentos.agent")

MAX_MODEL_RETRIES = 4
BACKOFF_BASE = 5.0  # seconds; doubles each retry


def _goal_message(kernel: "Kernel", proc: dict[str, Any]) -> str:
    parts = [f"Goal:\n{proc['goal']}"]
    if proc["parent"] is not None:
        parts.append(f"(You were started by process {proc['parent']}; your finish() result is returned to it.)")
    memories = kernel.memory.recall(proc["goal"], k=3)
    if memories:
        lines = "\n".join(f"- {m['content'][:400]}" for m in memories)
        parts.append(f"Possibly relevant long-term memories:\n{lines}")
    return "\n\n".join(parts)


def repair_history(messages: list[dict[str, Any]]) -> None:
    """After a crash/restart, make sure every requested tool call has a result."""
    if not messages:
        return
    # Find the last assistant message with tool calls and check its results follow.
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if m.get("role") == "assistant":
            answered = {r.get("tool_call_id") for r in messages[i + 1:] if r.get("role") == "tool"}
            for tc in m.get("tool_calls") or []:
                if tc["id"] not in answered:
                    messages.append({
                        "role": "tool", "tool_call_id": tc["id"], "name": tc["name"],
                        "content": "error: interrupted by an AgentOS restart before this finished; re-run if needed.",
                    })
            return


async def _call_model(kernel: "Kernel", pid: int, model: Any, system: str,
                      messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelResponse:
    for attempt in range(MAX_MODEL_RETRIES):
        await kernel.ratelimiter.acquire(model.name)
        try:
            resp = await model.complete(system, messages, tools)
            kernel.audit(pid, "model_call", {"model": model.name, **resp.usage,
                                             "tool_calls": [tc.name for tc in resp.tool_calls]})
            return resp
        except ModelError as e:
            kernel.audit(pid, "model_error", {"model": model.name, "error": str(e)[:1000], "attempt": attempt + 1})
            if not e.retryable or attempt == MAX_MODEL_RETRIES - 1:
                raise
            await asyncio.sleep(min(60, BACKOFF_BASE * 2 ** attempt))
    raise ModelError("unreachable", retryable=False)


async def run_process(kernel: "Kernel", pid: int) -> None:
    from .kernel import FAILED, KILLED, PENDING, RUNNING, DONE, TERMINAL

    proc = kernel.get(pid, with_messages=True)
    if proc is None or proc["state"] != PENDING:
        return
    profile = kernel.profiles.get(proc["profile"])
    if profile is None:
        kernel._finish(pid, FAILED, error=f"profile '{proc['profile']}' no longer exists")
        return
    try:
        model = kernel.model_for(profile)
    except ModelError as e:
        kernel._finish(pid, FAILED, error=str(e))
        return

    kernel._update(pid, state=RUNNING)
    messages: list[dict[str, Any]] = proc["messages"] or [{"role": "user", "content": _goal_message(kernel, proc)}]
    repair_history(messages)
    steps = proc["steps"]
    max_steps = profile.max_steps or kernel.config.max_steps
    system = profile.system_prompt(pid, kernel.profiles)
    tool_schemas = kernel.tools.schemas(profile.tools)

    try:
        while steps < max_steps:
            current = kernel.get(pid)
            if current is None or current["state"] in TERMINAL:  # killed by another process (e.g. the CLI)
                kernel._done_events.setdefault(pid, asyncio.Event()).set()
                return
            context =trim_context(messages, kernel.config.context_char_limit)
            resp = await _call_model(kernel, pid, model, system, context, tool_schemas)
            steps += 1
            messages.append({"role": "assistant", "content": resp.text,
                             "tool_calls": [tc.to_dict() for tc in resp.tool_calls]})
            kernel._save(pid, messages, steps)

            if not resp.tool_calls:  # plain text reply = the process's final output
                kernel._finish(pid, DONE, result=resp.text)
                return

            final: str | None = None
            for tc in resp.tool_calls:
                if tc.name == "finish":
                    finished, note = await kernel.on_finish(pid)  # review + merge for isolated agents
                    if finished:
                        final = str(tc.args.get("result") or resp.text or "")
                        final = f"{final}\n\n{note}" if note else final
                        out = "ok"
                    else:
                        out = note  # reviewer feedback; the agent keeps working
                else:
                    out = await kernel.syscall(pid, tc.name, tc.args)
                messages.append({"role": "tool", "tool_call_id": tc.id, "name": tc.name, "content": out})
                kernel._save(pid, messages, steps)
                if (kernel.get(pid) or {}).get("state") in TERMINAL:
                    return  # killed while a tool ran
            if final is not None:
                kernel._finish(pid, DONE, result=final)
                return

            if steps == max_steps - 2:
                messages.append({"role": "user", "content": "You have 2 steps left. Call finish() with your best answer now."})
        kernel._finish(pid, FAILED, error=f"step limit ({max_steps}) reached without finish()")
    except asyncio.CancelledError:
        kernel._save(pid, messages, steps)
        if not kernel.shutting_down:
            kernel._finish(pid, KILLED, error="cancelled")
        raise
    except ModelError as e:
        kernel._finish(pid, FAILED, error=str(e))
    except Exception as e:
        log.exception("process %s crashed", pid)
        kernel.audit(pid, "crash", {"traceback": traceback.format_exc()[-4000:]})
        kernel._finish(pid, FAILED, error=f"{type(e).__name__}: {e}")
