"""AgentOS under JARVIS (2026-11-23): durable background AI agents.

JARVIS's existing background jobs (research.delegate, coding.delegate, deep
research) are single threads that live in memory: a restart loses them, they
can't split a job between several AIs, and nobody checks the work in between.
AgentOS (the `agentos/` package) is a small operating system for agents:
processes with PIDs, a scheduler, approvals, private workspaces for coders,
a reviewer that checks every diff, crash recovery and an audit log.

This module wires it into JARVIS WITHOUT replacing anything:

  Brain     Agents think with JARVIS's own free model ladder: the Gemini fast
            ladder (shared per-model cooldowns with gemini_client), then the
            free OpenAI-compatible providers from free_brain (shared
            cooldowns too). No new keys, no paid models.
  Tools     Agents get a short allowlist of JARVIS's read-only, NON-PERSONAL
            catalogue tools (web search, page reading, research, news, quotes,
            time, PC diagnostics). Every call goes through the same ToolGateway
            as the conversation, so it is validated, gated by the emergency
            stop, time-limited and recorded. Nothing that changes the PC is
            exposed, and neither is personal data (email, calendar, memory):
            agents think with third-party models and can open any web page, so
            a page could otherwise trick one into leaking your email in a URL.
            AGENTOS_JARVIS_TOOLS adds more read-only tools if you accept that.
  Coding    The coder agent works in a private copy of agentos_data/workspace;
            its `claude_code` tool runs through claude_worker.run_job with the
            same containment (acceptEdits, CODING_TOOLS, dev-team plugin).
            Every change is reviewed by a reviewer agent before it's merged.
  Approvals Risky agent actions (shell commands without Docker, Claude Code)
            wait in a queue. JARVIS announces the request (speaker + Telegram)
            and the owner answers with agents.approve -- by voice or Telegram.
            Unanswered requests are denied after AGENTOS_APPROVAL_TIMEOUT.
  Safety    The emergency stop / panic hotkey kills every agent.
  Reports   A finished job is announced, shown on the dashboard stage and
            sent to Telegram in full.

Settings (.env, all optional):
  AGENTOS_ENABLED=1          start the agent runtime with JARVIS (0 = only on first use)
  AGENTOS_HOME               data folder (default: agentos_data next to this file)
  AGENTOS_MODEL              override the brain, e.g. ollama/qwen2.5 (default: JARVIS ladder)
  AGENTOS_GEMINI_MODELS      comma list replacing the Gemini fast ladder for agents
  AGENTOS_DASHBOARD=1        AgentOS dashboard on http://127.0.0.1:8765 (needs fastapi+uvicorn)
  AGENTOS_DOCKER_IMAGE       e.g. python:3.12-slim -> shell commands run in Docker, no approval needed
  AGENTOS_JARVIS_TOOLS       extra read-only catalogue tools for agents, e.g. calendar.list
  plus every AGENTOS_* setting from agentos/README.md
"""
from __future__ import annotations

import asyncio
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent
LADDER = "jarvis-ladder"
DASHBOARD_PORT = int(os.getenv("AGENTOS_DASHBOARD_PORT", "8765"))

_lock = threading.RLock()
_loop: asyncio.AbstractEventLoop | None = None
_thread: threading.Thread | None = None
_kernel = None
_speaker: Callable[[str], Any] | None = None
_dashboard_url = ""
_JSON_TYPES = {"string", "integer", "number", "boolean", "array", "object"}
# Read-only, non-personal catalogue tools agents may use by default.
DEFAULT_AGENT_TOOLS = ("web.search", "web.read_page", "web.research", "news.get", "stocks.quote",
                       "datetime.current", "system.diagnostics")


def _home() -> Path:
    return Path(os.getenv("AGENTOS_HOME", "") or ROOT / "agentos_data")


# ---------------------------------------------------------------- the brain

class LadderModel:
    """Tries JARVIS's free models in order until one answers.

    Gemini models come from gemini_client's fast ladder and respect (and
    update) its per-model cooldowns; free providers come from free_brain and
    respect (and update) its cooldowns. Both factories are injectable so the
    ladder is testable without network or keys.
    """

    name = LADDER

    def __init__(self, gemini_models: Callable[[], list[str]] | None = None,
                 make_gemini: Callable[[str], Any] | None = None,
                 note_gemini_failure: Callable[[str, Exception], None] | None = None,
                 free_models: Callable[[], list[Any]] | None = None,
                 note_free_failure: Callable[[str, Exception], None] | None = None):
        self._gemini_models = gemini_models or _jarvis_gemini_models
        self._make_gemini = make_gemini or _jarvis_gemini
        self._note_gemini = note_gemini_failure or _note_gemini_failure
        self._free_models = free_models or _jarvis_free_models
        self._note_free = note_free_failure or _note_free_failure
        self._cache: dict[str, Any] = {}
        self.last_used = ""

    async def complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]):
        from agentos.models import ModelError

        errors: list[str] = []
        for model_name in self._gemini_models():
            key = f"gemini/{model_name}"
            try:
                model = self._cache.get(key) or self._cache.setdefault(key, self._make_gemini(model_name))
                resp = await model.complete(system, messages, tools)
                self.last_used = key
                return resp
            except ModelError as exc:
                errors.append(f"{key}: {str(exc)[:120]}")
                self._note_gemini(model_name, exc)
        for label, model in self._free_models():
            try:
                resp = await model.complete(system, messages, tools)
                self.last_used = label
                return resp
            except ModelError as exc:
                errors.append(f"{label}: {str(exc)[:120]}")
                self._note_free(label.split("/", 1)[0], exc)
        detail = "; ".join(errors[-4:]) or "no Gemini key and no free provider keys in .env"
        raise ModelError(f"No free model could answer right now ({detail})", retryable=bool(errors))


def _jarvis_gemini_models() -> list[str]:
    override = [m.strip() for m in os.getenv("AGENTOS_GEMINI_MODELS", "").split(",") if m.strip()]
    try:
        import config
        import gemini_client
        if not getattr(config, "GEMINI_API_KEY", ""):
            return []
        return gemini_client._ready(override or list(gemini_client.FAST_MODELS))
    except Exception:
        return override


def _jarvis_gemini(model_name: str):
    from agentos.models.gemini import GeminiModel
    client = None
    try:
        import genai_factory
        client = genai_factory.make_client(90.0)
    except Exception:
        pass
    return GeminiModel(model_name, client=client)


def _note_gemini_failure(model_name: str, exc: Exception) -> None:
    try:
        import gemini_client
        gemini_client._note_model_failure(model_name, exc)
    except Exception:
        pass


def _jarvis_free_models() -> list[tuple[str, Any]]:
    try:
        import free_brain
        from agentos.models.openai_compat import OpenAICompatModel
    except Exception:
        return []
    out = []
    for p in free_brain.available():
        out.append((f"{p.name}/{p.model}", OpenAICompatModel(
            p.name, p.model, base_url=p.base_url, api_key=p.api_key, headers=dict(p.extra_headers))))
    return out


def _note_free_failure(provider_name: str, exc: Exception) -> None:
    try:
        import free_brain
        free_brain.mark_failure(provider_name, exc)
    except Exception:
        pass


def _model_factory(spec: str):
    if spec == LADDER:
        return LadderModel()
    from agentos.models import make_model
    return make_model(spec)


# ---------------------------------------------------------------- JARVIS tools for agents

def agent_tool_name(spec_name: str) -> str:
    """Catalogue name -> a function name every provider accepts (no dots)."""
    return "jarvis_" + re.sub(r"[^a-zA-Z0-9_]", "_", spec_name)


def agent_safe_specs(specs=None, allow=None) -> list:
    """The catalogue tools a background agent may call.

    Two independent gates: the tool must be on the allowlist (defaults plus
    AGENTOS_JARVIS_TOOLS) AND be a pure read with no confirmation. Listing a
    tool that changes anything in AGENTOS_JARVIS_TOOLS does nothing.
    """
    from agent import catalog
    from agent.ledger import SideEffect

    if allow is None:
        extra = [t.strip() for t in os.getenv("AGENTOS_JARVIS_TOOLS", "").split(",") if t.strip()]
        allow = set(DEFAULT_AGENT_TOOLS) | set(extra)
    chosen = []
    for spec in specs if specs is not None else catalog.all_specs():
        if spec.name not in allow:
            continue
        if spec.name.startswith("agents."):
            continue  # agents don't start or approve agents through JARVIS
        if spec.side_effect is not SideEffect.NONE or spec.requires_confirmation:
            continue
        if spec.permission not in ("safe", "external"):
            continue  # sensitive reads (clipboard, screen...) stay with the owner even if listed
        chosen.append(spec)
    return chosen


def register_jarvis_tools(kernel, gateway=None, specs=None) -> list[str]:
    """Expose the read-only catalogue tools to agents, executed via the ToolGateway."""
    from agentos import Tool
    from agent.ledger import ExecutionLedger

    if gateway is None:
        from agent.gateway import gateway as default_gateway
        gateway = default_gateway
    names = []
    for spec in agent_safe_specs(specs):
        props = {k: {"type": v if v in _JSON_TYPES else "string"} for k, v in spec.parameters.items()}
        params: dict[str, Any] = {"type": "object", "properties": props}
        if spec.required:
            params["required"] = list(spec.required)

        async def run(ctx, _spec=spec, **arguments):
            ledger = ExecutionLedger()
            record = await asyncio.to_thread(gateway.execute, _spec.name, arguments, ledger)
            out: dict[str, Any] = {"state": record.state.value, "message": record.message}
            if record.data:
                out["data"] = record.data
            if record.error_code:
                out["error"] = record.error_code
            return out

        name = agent_tool_name(spec.name)
        # The gateway enforces the tool's own timeout; AgentOS's limit is only a backstop.
        kernel.tools.register(Tool(name=name, description=f"(JARVIS) {spec.description}",
                                   func=run, parameters=params))
        names.append(name)
    return names


def configure_profiles(kernel, jarvis_tools: list[str]) -> None:
    """Give working agents JARVIS's read tools; prefer JARVIS's web tools over AgentOS's own."""
    replace = {"web_search": "jarvis_web_search", "web_fetch": "jarvis_web_read_page"}
    for profile in kernel.profiles.values():
        if profile.name == "reviewer":
            continue
        tools = [t for t in profile.tools if not (t in replace and replace[t] in jarvis_tools)]
        profile.tools = tools + [t for t in jarvis_tools if t not in tools]


def register_claude_code(kernel) -> None:
    """Replace AgentOS's raw `claude -p` tool with JARVIS's contained claude_worker."""
    from agentos import APPROVAL, Tool

    async def claude_code(ctx, task: str, timeout: int = 1800) -> str:
        import claude_worker
        if not claude_worker.available():
            return "error: Claude Code isn't installed on this PC (launchers\\INSTALL_CLAUDE_CODE)."
        folder = ctx.kernel.workspace_for(ctx.pid).root
        text = (f"{task}\n\nRules:\n- Work only inside this folder.\n- No installs, no deleting outside it.\n"
                + getattr(claude_worker, "TEAM_STEPS", ""))
        result = await asyncio.to_thread(
            claude_worker.run_job, f"agentos_{ctx.pid}", text, timeout=int(timeout), cwd=folder,
            allowed_tools=getattr(claude_worker, "CODING_TOOLS", claude_worker.ALLOWED_TOOLS))
        if not result.get("ok"):
            return f"error: {result.get('message', 'Claude Code failed')}"
        return result.get("message", "done")

    kernel.tools.register(Tool(
        name="claude_code", func=claude_code, risk=APPROVAL, long_running=True,
        description="Hand a coding task to Claude Code (with Jarvis's dev team: planner, tester, reviewers) "
                    "running in your workspace. Needs the owner's approval. One job at a time.",
        parameters={"type": "object", "properties": {"task": {"type": "string"},
                                                     "timeout": {"type": "integer"}}, "required": ["task"]}))


# ---------------------------------------------------------------- announcements

def _say(text: str) -> None:
    """Speak/notify off the agent loop (speaking can block for seconds)."""
    speaker = _speaker

    def run():
        try:
            if speaker:
                speaker(text)
            else:
                print(f"[agents] {text}")
        except Exception as exc:
            print(f"[agents] announce failed: {exc}")

    threading.Thread(target=run, name="agentos-announce", daemon=True).start()


def _notify_full(title: str, tag: str, text: str) -> None:
    try:
        import dashboard_bridge
        dashboard_bridge.show_text_stage(title, tag, text)
    except Exception:
        pass
    try:
        import telegram_channel
        telegram_channel.notify(f"{title} {tag}\n\n{text}"[:3900])
    except Exception:
        pass


def _first_sentence(text: str, limit: int = 180) -> str:
    text = " ".join((text or "").split())
    cut = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    return (cut if len(cut) <= limit else cut[:limit].rsplit(" ", 1)[0] + "...") or "done"


def _on_event(entry: dict) -> None:
    kind, pid, data = entry["kind"], entry["pid"], entry["data"]
    kernel = _kernel
    if kernel is None:
        return
    if kind == "approval_requested":
        args = ", ".join(f"{k}={str(v)[:80]}" for k, v in (data.get("args") or {}).items())
        _say(f"Agent {pid} wants to use {data['tool']}. Say approve agent request {data['id']}, or deny it.")
        try:
            import telegram_channel
            telegram_channel.notify(f"Agent {pid} asks to run {data['tool']}({args}).\n"
                                    f"Reply: approve agent request {data['id']} -- or deny it.")
        except Exception:
            pass
    elif kind == "exit":
        proc = kernel.get(pid)
        if proc is None or proc["parent"] is not None:
            return  # only announce the jobs the owner started
        if data["state"] == "done":
            _say(f"Agent job {pid} is done: {_first_sentence(proc['result'])}")
            _notify_full("Agents", f"JOB {pid}", f"{proc['goal']}\n\n{proc['result']}")
        elif data["state"] == "failed":
            _say(f"Agent job {pid} didn't work: {_first_sentence(proc['error'] or '')}")


# ---------------------------------------------------------------- lifecycle

def _run(fn: Callable[[], Any], timeout: float = 30.0) -> Any:
    """Run a kernel call on the agent loop's thread and return its result."""
    async def call():
        out = fn()
        return await out if asyncio.iscoroutine(out) else out

    if _loop is None:
        raise RuntimeError("the agent runtime isn't running")
    return asyncio.run_coroutine_threadsafe(call(), _loop).result(timeout)


def start(speaker: Callable[[str], Any] | None = None, *, model=None, gateway=None,
          config=None, dashboard: bool | None = None) -> dict:
    """Start the agent runtime (idempotent). Unfinished agent jobs resume."""
    global _loop, _thread, _kernel, _speaker, _dashboard_url
    with _lock:
        if speaker is not None:
            _speaker = speaker
        if _kernel is not None:
            return {"status": "ok", "message": "The agent runtime is already running."}
        from agentos import Config, Kernel

        cfg = config or Config(home=_home())
        if config is None:
            cfg.model = os.getenv("AGENTOS_MODEL", "") or LADDER
        factory = (lambda spec: model) if model is not None else _model_factory

        loop = asyncio.new_event_loop()
        thread = threading.Thread(target=loop.run_forever, name="agentos", daemon=True)
        thread.start()

        async def boot():
            kernel = Kernel(cfg, model_factory=factory)
            jarvis_tools = register_jarvis_tools(kernel, gateway=gateway)
            configure_profiles(kernel, jarvis_tools)
            register_claude_code(kernel)
            kernel.subscribe(_on_event)
            # Count before starting: a resumed job can finish before start() returns.
            unfinished = len([p for p in kernel.ps() if p["state"] in ("pending", "running", "waiting")])
            await kernel.start()
            return kernel, unfinished

        try:
            kernel, resumed = asyncio.run_coroutine_threadsafe(boot(), loop).result(60)
        except Exception:
            loop.call_soon_threadsafe(loop.stop)
            raise
        _loop, _thread, _kernel = loop, thread, kernel

        try:
            from security.runtime import emergency_stop
            emergency_stop.register("agents", lambda: stop_agents(0))
        except Exception:
            pass

        want_dash = dashboard if dashboard is not None else os.getenv("AGENTOS_DASHBOARD", "1") != "0"
        if want_dash:
            try:
                _dashboard_url = _start_dashboard(kernel, loop)
            except Exception as exc:  # the dashboard is optional; the agents are not
                _dashboard_url = ""
                print(f"[agents] dashboard not started: {exc}")
        msg = "Agent runtime started." + (f" Resumed {resumed} unfinished agent(s)." if resumed else "")
        print(f"[agents] {msg} Brain: {cfg.model}. Data: {cfg.home}" + (f" Dashboard: {_dashboard_url}" if _dashboard_url else ""))
        return {"status": "ok", "message": msg}


def _start_dashboard(kernel, loop) -> str:
    try:
        import uvicorn
        from agentos.api import create_app
    except Exception:
        return ""  # fastapi/uvicorn not installed: everything else works without it
    import socket
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", DASHBOARD_PORT)) == 0:
            print(f"[agents] port {DASHBOARD_PORT} is busy; dashboard not started")
            return ""
    # 2026-12-03 (live log, every launch since 11-24): "[agents] runtime not
    # started: Unable to configure formatter 'default'". uvicorn's default
    # log_config builds a colour formatter that asks sys.stdout.isatty() --
    # under pythonw stdout is Jarvis's log tee -- and the failure took the
    # whole agent runtime down with the dashboard. Leave logging to Jarvis.
    server = uvicorn.Server(uvicorn.Config(create_app(kernel, manage_lifecycle=False), host="127.0.0.1",
                                           port=DASHBOARD_PORT, log_level="warning", log_config=None))
    server.install_signal_handlers = lambda: None  # not the main thread
    asyncio.run_coroutine_threadsafe(server.serve(), loop)
    return f"http://127.0.0.1:{DASHBOARD_PORT}"


def stop() -> None:
    """Shut the runtime down. Running agents resume on the next start."""
    global _loop, _thread, _kernel, _dashboard_url
    with _lock:
        if _kernel is None:
            return
        kernel = _kernel
        try:
            _run(_kernel.stop, timeout=30)
        finally:
            _loop.call_soon_threadsafe(_loop.stop)
            _thread.join(5)
            _loop, _thread, _kernel, _dashboard_url = None, None, None, ""
            # 2026-11-26: kernel.stop() leaves its SQLite connection open. Close it so
            # Windows can move or delete agentos_data (the bridge tests' temp folders
            # failed with WinError 32 on every teardown).
            db = getattr(kernel, "db", None)
            if db is not None:
                try:
                    db.close()
                except Exception:
                    pass


def running() -> bool:
    return _kernel is not None


def _ensure() -> None:
    if _kernel is None:
        start()


# ---------------------------------------------------------------- tools for the JARVIS brain

def start_agents(goal: str, profile: str = "") -> dict:
    """Start a team of background AI agents on a bigger, multi-step goal. An
    orchestrator plans it, hands parts to researcher / coder agents (in
    parallel when it can), checks their work and combines it. Coding happens
    in a private copy and is reviewed before it's kept. Survives restarts;
    you're told when it's done.

    Args:
        goal: The complete goal in the owner's words, with every detail.
        profile: Optional: orchestrator (default), researcher, coder or general.
    """
    goal = (goal or "").strip()
    if len(goal) < 5:
        return {"status": "needs_user", "message": "What should the agents work on?"}
    try:
        _ensure()
        pid = _run(lambda: _kernel.spawn(goal, (profile or "orchestrator").strip().lower()))
    except Exception as exc:
        return {"status": "failed", "message": f"I couldn't start the agents: {exc}"}
    where = f" You can watch them at {_dashboard_url}." if _dashboard_url else ""
    return {"status": "ok", "pid": pid,
            "message": f"Agent job {pid} started. I'll tell you when it's done.{where}"}


def agents_status(pid: int = 0) -> dict:
    """What the background agents are doing: running jobs, results of recent
    ones, and any requests waiting for the owner's approval.

    Args:
        pid: Optional job number for details on one job (0 = overview).
    """
    if _kernel is None:
        return {"status": "ok", "message": "The agent runtime isn't running; no agent jobs."}
    k = _kernel
    if pid:
        proc = k.get(int(pid))
        if proc is None:
            return {"status": "failed", "message": f"There's no agent job {pid}."}
        kids = k.ps(parent=int(pid))
        text = f"Job {pid} ({proc['profile']}) is {proc['state']} after {proc['steps']} steps."
        if kids:
            text += " Helpers: " + ", ".join(f"{c['pid']} {c['profile']} {c['state']}" for c in kids) + "."
        if proc["result"]:
            text += f" Result: {proc['result'][:1500]}"
        if proc["error"]:
            text += f" Problem: {proc['error'][:300]}"
        return {"status": "ok", "message": text, "job": proc}
    roots = [p for p in k.ps(limit=50) if p["parent"] is None][:8]
    pending = k.pending_approvals()
    if not roots and not pending:
        return {"status": "ok", "message": "No agent jobs yet."}
    lines = [f"Job {p['pid']} {p['state']}: {p['goal'][:70]}" for p in roots]
    lines += [f"Waiting for you: request {a['id']}, agent {a['pid']} wants {a['tool']}" for a in pending]
    if _dashboard_url:
        lines.append(f"Dashboard: {_dashboard_url}")
    return {"status": "ok", "message": "; ".join(lines), "jobs": roots, "approvals": pending}


def stop_agents(pid: int = 0) -> dict:
    """Stop one background agent job (and its helpers), or all of them.

    Args:
        pid: The job number to stop; 0 stops every running agent.
    """
    if _kernel is None:
        return {"status": "ok", "message": "No agents are running."}
    k = _kernel
    try:
        if pid:
            ok = _run(lambda: k.kill(int(pid), reason="stopped by the owner"))
            return {"status": "ok" if ok else "failed",
                    "message": f"Stopped agent job {pid}." if ok else f"Agent job {pid} isn't running."}
        active = [p["pid"] for p in k.ps() if p["parent"] is None and p["state"] in ("pending", "running", "waiting")]
        for p in active:
            _run(lambda p=p: k.kill(p, reason="stopped by the owner"))
        return {"status": "ok", "message": f"Stopped {len(active)} agent job(s)." if active else "No agents were running."}
    except Exception as exc:
        return {"status": "failed", "message": f"I couldn't stop the agents: {exc}"}


def approve_agent_request(request_id: int, approve: bool = True) -> dict:
    """Answer an agent's request to do something risky (run a command, use
    Claude Code). Only when the OWNER says approve or deny.

    Args:
        request_id: The request number JARVIS announced.
        approve: True to allow it, False to deny it.
    """
    if _kernel is None:
        return {"status": "failed", "message": "No agents are running."}
    ok = _run(lambda: _kernel.decide(int(request_id), bool(approve)))
    if not ok:
        return {"status": "failed", "message": f"There's no open agent request {request_id}."}
    return {"status": "ok", "message": f"{'Approved' if approve else 'Denied'} agent request {request_id}."}
