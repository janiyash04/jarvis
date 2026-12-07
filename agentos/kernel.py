"""The AgentOS kernel: process table, system calls, permissions, approvals, audit log, timers."""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
from typing import Any, Awaitable, Callable

from . import changeset
from .config import Config
from .db import DB
from .memory import MemoryStore
from .models import Model, make_model
from .profiles import Profile, load_profiles
from .sandbox import Workspace
from .scheduler import RateLimiter, Scheduler
from .tools import APPROVAL, ToolContext, ToolRegistry

log = logging.getLogger("agentos")

PENDING, RUNNING, WAITING, DONE, FAILED, KILLED = "pending", "running", "waiting", "done", "failed", "killed"
TERMINAL = {DONE, FAILED, KILLED}
ACTIVE = {PENDING, RUNNING, WAITING}

ApprovalHandler = Callable[[dict[str, Any]], Awaitable[bool]]


class KernelError(RuntimeError):
    pass


class Kernel:
    def __init__(
        self,
        config: Config | None = None,
        *,
        model_factory: Callable[[str], Model] = make_model,
        profiles: dict[str, Profile] | None = None,
        approval_handler: ApprovalHandler | None = None,
        db: DB | None = None,
    ):
        self.config = config or Config()
        self.config.ensure_dirs()
        self.db = db or DB(self.config.db_path)
        self.memory = MemoryStore(self.db)
        self.workspace = Workspace(self.config.workspace)
        self.tools = ToolRegistry()
        from .builtin_tools import register_builtin_tools

        register_builtin_tools(self.tools)
        self.profiles = profiles or load_profiles(self.config.home / "profiles.json")
        self.model_factory = model_factory
        self.approval_handler = approval_handler
        self.ratelimiter = RateLimiter(self.config.requests_per_minute)
        from .agent import run_process

        self.scheduler = Scheduler(self.config.max_concurrent, lambda pid: run_process(self, pid))
        self._models: dict[str, Model] = {}
        self._workspaces: dict[int, Workspace] = {}
        self._done_events: dict[int, asyncio.Event] = {}
        self._approvals: dict[int, asyncio.Future[bool]] = {}
        self._subscribers: list[Callable[[dict[str, Any]], None]] = []
        self._timer_task: asyncio.Task[None] | None = None
        self.started = False
        self.shutting_down = False

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        if self.started:
            return
        self.started = True
        self.shutting_down = False
        # Approvals can't survive a restart: their waiting coroutine is gone.
        self.db.execute("UPDATE approvals SET status='expired', decided=? WHERE status='pending'", (time.time(),))
        # Resume processes that were active when the OS last stopped.
        for row in self.db.query(
            "SELECT pid, priority FROM processes WHERE state IN (?,?,?) ORDER BY pid", (PENDING, RUNNING, WAITING)
        ):
            self._update(row["pid"], state=PENDING)
            self.scheduler.submit(row["pid"], row["priority"])
            self.audit(row["pid"], "resume", {})
        self.scheduler.start()
        self._timer_task = asyncio.create_task(self._timer_loop(), name="agentos-timers")
        self.audit(None, "boot", {"model": self.config.model, "max_concurrent": self.config.max_concurrent})

    async def stop(self) -> None:
        self.shutting_down = True
        if self._timer_task:
            self._timer_task.cancel()
            await asyncio.gather(self._timer_task, return_exceptions=True)
            self._timer_task = None
        for fut in self._approvals.values():
            if not fut.done():
                fut.cancel()
        await self.scheduler.stop()
        self.audit(None, "shutdown", {})
        self.started = False

    async def __aenter__(self) -> "Kernel":
        await self.start()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.stop()

    # ------------------------------------------------------------------ models
    def model_for(self, profile: Profile) -> Model:
        spec = profile.model or self.config.model
        if spec not in self._models:
            self._models[spec] = self.model_factory(spec)
        return self._models[spec]

    # ------------------------------------------------------------------ processes
    def spawn(self, goal: str, profile: str = "orchestrator", parent: int | None = None, priority: int = 5,
              internal: bool = False) -> int:
        """Create a process. `internal` spawns (e.g. the reviewer) skip the process/depth limits."""
        if not goal or not goal.strip():
            raise KernelError("goal must not be empty")
        if profile not in self.profiles:
            raise KernelError(f"unknown profile '{profile}'. Available: {', '.join(self.profiles)}")
        active = self.db.one(
            "SELECT COUNT(*) AS n FROM processes WHERE state IN (?,?,?)", (PENDING, RUNNING, WAITING)
        )["n"]
        if active >= self.config.max_processes and not internal:
            raise KernelError(f"process limit reached ({self.config.max_processes} active)")
        depth = 0
        if parent is not None:
            p = self.get(parent)
            if p is None:
                raise KernelError(f"parent process {parent} does not exist")
            depth = p["depth"] + 1
            if depth > self.config.max_depth and not internal:
                raise KernelError(f"max agent nesting depth ({self.config.max_depth}) reached; do this yourself")
        priority = max(0, min(9, int(priority)))
        now = time.time()
        cur = self.db.execute(
            "INSERT INTO processes(parent, profile, goal, state, priority, depth, created, updated) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (parent, profile, goal.strip(), PENDING, priority, depth, now, now),
        )
        pid = int(cur.lastrowid)
        self.audit(pid, "spawn", {"profile": profile, "parent": parent, "goal": goal[:500]})
        if self.started:
            self.scheduler.submit(pid, priority)
        return pid

    def get(self, pid: int, with_messages: bool = False) -> dict[str, Any] | None:
        row = self.db.one("SELECT * FROM processes WHERE pid = ?", (pid,))
        if row is None:
            return None
        msgs = row.pop("messages")
        if with_messages:
            row["messages"] = json.loads(msgs)
        return row

    def ps(self, state: str | None = None, parent: int | None = None, limit: int = 200) -> list[dict[str, Any]]:
        sql = "SELECT pid, parent, profile, goal, state, priority, depth, steps, result, error, created, updated FROM processes"
        where, params = [], []
        if state:
            where.append("state = ?")
            params.append(state)
        if parent is not None:
            where.append("parent = ?")
            params.append(parent)
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY pid DESC LIMIT ?"
        params.append(limit)
        return self.db.query(sql, tuple(params))

    def kill(self, pid: int, reason: str = "killed") -> bool:
        proc = self.get(pid)
        if proc is None or proc["state"] in TERMINAL:
            return False
        for child in self.db.query("SELECT pid FROM processes WHERE parent = ? AND state IN (?,?,?)",
                                   (pid, PENDING, RUNNING, WAITING)):
            self.kill(child["pid"], reason=f"parent {pid} {reason}")
        self._finish(pid, KILLED, error=reason)
        self.scheduler.cancel(pid)
        return True

    async def wait(self, pid: int, timeout: float | None = None, waiter: int | None = None) -> dict[str, Any]:
        """Block until `pid` exits. A waiting process releases its scheduler slot meanwhile."""
        proc = self.get(pid)
        if proc is None:
            raise KernelError(f"no such process {pid}")
        if proc["state"] in TERMINAL:
            return proc
        ev = self._done_events.setdefault(pid, asyncio.Event())
        if waiter is not None:
            self._update(waiter, state=WAITING)
        try:
            async with self.scheduler.blocked(waiter):
                await asyncio.wait_for(ev.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            pass
        finally:
            if waiter is not None and self.get(waiter)["state"] == WAITING:
                self._update(waiter, state=RUNNING)
        return self.get(pid)  # type: ignore[return-value]

    async def run(self, goal: str, profile: str = "orchestrator", timeout: float | None = None) -> dict[str, Any]:
        """Convenience: spawn a process and wait for it. Starts the kernel if needed."""
        if not self.started:
            await self.start()
        pid = self.spawn(goal, profile)
        return await self.wait(pid, timeout=timeout)

    def _update(self, pid: int, **fields: Any) -> None:
        fields["updated"] = time.time()
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.db.execute(f"UPDATE processes SET {cols} WHERE pid = ?", (*fields.values(), pid))

    def _save(self, pid: int, messages: list[dict[str, Any]], steps: int) -> None:
        self._update(pid, messages=json.dumps(messages, ensure_ascii=False, default=str), steps=steps)

    def _finish(self, pid: int, state: str, result: str | None = None, error: str | None = None) -> None:
        current = self.get(pid)
        if current is None or current["state"] in TERMINAL:
            return
        self._update(pid, state=state, result=result, error=error)
        self.audit(pid, "exit", {"state": state, "result": (result or "")[:1000], "error": error})
        self._done_events.setdefault(pid, asyncio.Event()).set()

    # ------------------------------------------------------------------ system calls
    async def syscall(self, pid: int, name: str, args: dict[str, Any]) -> str:
        proc = self.get(pid)
        if proc is None:
            return "error: no such process"
        profile = self.profiles.get(proc["profile"])
        if profile is None or name not in profile.tools:
            self.audit(pid, "denied", {"tool": name, "reason": "not permitted for profile"})
            allowed = ", ".join(profile.tools) if profile else ""
            return f"error: permission denied: profile '{proc['profile']}' cannot use '{name}'. Allowed: {allowed}"
        args = args or {}
        err = self.tools.validate(name, args)
        if err:
            return f"error: {err}"
        tool = self.tools.get(name)
        assert tool is not None
        self.audit(pid, "syscall", {"tool": name, "args": _clip(args, 2000)})
        sandboxed = tool.safe_in_sandbox and self.config.trust_docker and self.docker_sandbox_active
        if tool.risk == APPROVAL and not sandboxed and not await self.request_approval(pid, name, args):
            self.audit(pid, "denied", {"tool": name, "reason": "approval denied"})
            return f"error: the user denied permission to run '{name}' with these arguments. Try another approach."
        ctx = ToolContext(kernel=self, pid=pid, profile=proc["profile"])
        started = time.monotonic()
        try:
            if tool.long_running:
                out = await tool(ctx, args)
            else:
                out = await asyncio.wait_for(tool(ctx, args), timeout=self.config.tool_timeout)
        except asyncio.TimeoutError:
            out = f"error: '{name}' timed out after {self.config.tool_timeout:.0f}s"
        except asyncio.CancelledError:
            raise
        except Exception as e:  # tools must never crash the agent
            out = f"error: {type(e).__name__}: {e}"
        text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, default=str)
        limit = self.config.tool_output_limit
        if len(text) > limit:
            text = text[:limit] + f"\n...[truncated {len(text) - limit} chars]"
        self.audit(pid, "result", {"tool": name, "ms": int((time.monotonic() - started) * 1000), "output": text[:2000]})
        return text

    # ------------------------------------------------------------------ workspaces (shared / private / parent's)
    @property
    def docker_sandbox_active(self) -> bool:
        return bool(self.config.docker_image) and shutil.which("docker") is not None

    def _sandbox_paths(self, pid: int):
        root = self.config.sandboxes
        return root / str(pid), root / f"{pid}.base.json"

    def workspace_for(self, pid: int | None) -> Workspace:
        """The folder a process sees: the shared workspace, its own private copy, or its parent's."""
        if pid is None:
            return self.workspace
        if pid in self._workspaces:
            return self._workspaces[pid]
        proc = self.get(pid)
        profile = self.profiles.get(proc["profile"]) if proc else None
        mode = profile.workspace if profile else "shared"
        if mode == "isolated":
            sandbox, base = self._sandbox_paths(pid)
            changeset.create_sandbox(self.workspace.root, sandbox, base)
            ws = Workspace(sandbox)
        elif mode == "parent" and proc and proc["parent"] is not None:
            ws = self.workspace_for(proc["parent"])
        else:
            ws = self.workspace
        self._workspaces[pid] = ws
        return ws

    def is_isolated(self, pid: int) -> bool:
        proc = self.get(pid)
        profile = self.profiles.get(proc["profile"]) if proc else None
        return bool(profile and profile.workspace == "isolated")

    def changes(self, pid: int) -> tuple[changeset.Changes, str]:
        """What an isolated process changed so far, and the unified diff."""
        if self.get(pid) is None:
            return changeset.Changes(), ""
        sandbox, base_file = self._sandbox_paths(pid)
        if not sandbox.exists():
            return changeset.Changes(), ""
        ch = changeset.compute_changes(changeset.load_base(base_file), sandbox)
        return ch, changeset.unified_diff(self.workspace.root, sandbox, ch)

    async def on_finish(self, pid: int) -> tuple[bool, str]:
        """Called when a process calls finish(). For isolated processes: review, then merge.

        Returns (finished, note). finished=False means the reviewer sent it back; `note` is the feedback.
        """
        if not self.is_isolated(pid):
            return True, ""
        proc = self.get(pid)
        profile = self.profiles[proc["profile"]]
        sandbox, base_file = self._sandbox_paths(pid)
        ch, diff = self.changes(pid)
        if not ch:
            self._discard_sandbox(pid)
            return True, ""

        if profile.review and "reviewer" in self.profiles:
            rounds = self.db.one("SELECT COUNT(*) AS n FROM audit WHERE pid = ? AND kind = 'review'", (pid,))["n"]
            if rounds >= self.config.max_review_rounds:
                self.audit(pid, "merge_skipped", {"reason": "review rounds exhausted", "changes": ch.summary()})
                return True, (f"[NOT MERGED: the reviewer rejected the changes {rounds} times. They are kept in "
                              f"{sandbox} for you to inspect. Changes: {ch.summary()}]")
            goal = (f"Review these changes.\n\nThe agent's goal was:\n{proc['goal']}\n\n"
                    f"Files {ch.summary()}\n\nDiff:\n{diff or '(no text diff)'}")
            rid = self.spawn(goal, "reviewer", parent=pid, priority=max(0, proc["priority"] - 1), internal=True)
            review = await self.wait(rid, waiter=pid)
            verdict = (review["result"] or review["error"] or "").strip()
            approved = review["state"] == "done" and verdict.upper().startswith("APPROVE")
            self.audit(pid, "review", {"round": rounds + 1, "reviewer": rid, "approved": approved,
                                       "verdict": verdict[:1000]})
            if not approved:
                left = self.config.max_review_rounds - rounds - 1
                return False, (f"Your changes were NOT accepted yet. Reviewer (pid {rid}) said:\n{verdict}\n\n"
                               f"Fix these in your workspace, check they work, then call finish() again. "
                               f"({left} review round{'s' if left != 1 else ''} left.)")

        applied, conflicts = changeset.merge(self.workspace.root, sandbox, changeset.load_base(base_file), ch)
        self.audit(pid, "merge", {"applied": applied, "conflicts": conflicts})
        if conflicts:
            return True, (f"[Merged: {', '.join(applied) or 'nothing'}. CONFLICTS (changed by someone else "
                          f"meanwhile, not merged): {', '.join(conflicts)}. Your versions are kept in {sandbox}.]")
        self._discard_sandbox(pid)
        return True, f"[Merged into the shared workspace: {', '.join(applied)}]"

    def _discard_sandbox(self, pid: int) -> None:
        sandbox, base_file = self._sandbox_paths(pid)
        shutil.rmtree(sandbox, ignore_errors=True)
        base_file.unlink(missing_ok=True)
        self._workspaces.pop(pid, None)

    def clean_sandboxes(self) -> list[int]:
        """Delete private workspaces of processes that have exited. Returns the pids cleaned."""
        cleaned = []
        root = self.config.sandboxes
        if not root.exists():
            return cleaned
        for d in root.iterdir():
            if d.is_dir() and d.name.isdigit():
                proc = self.get(int(d.name))
                if proc is None or proc["state"] in TERMINAL:
                    self._discard_sandbox(int(d.name))
                    cleaned.append(int(d.name))
        return sorted(cleaned)

    # ------------------------------------------------------------------ approvals
    async def request_approval(self, pid: int, tool: str, args: dict[str, Any]) -> bool:
        auto = self.config.auto_approve
        if "all" in auto or tool in auto:
            return True
        # Mark the process waiting and register the answer slot BEFORE the request becomes
        # visible (row + event), so nobody can see or answer a request the kernel isn't ready for.
        self._update(pid, state=WAITING)
        fut: asyncio.Future[bool] | None = None
        if self.approval_handler is None:
            fut = asyncio.get_running_loop().create_future()
        aid = int(self.db.execute(
            "INSERT INTO approvals(pid, tool, args, status, created) VALUES (?,?,?,?,?)",
            (pid, tool, json.dumps(args, ensure_ascii=False, default=str), "pending", time.time()),
        ).lastrowid)
        if fut is not None:
            self._approvals[aid] = fut
        info = {"id": aid, "pid": pid, "tool": tool, "args": args}
        self.audit(pid, "approval_requested", info)
        approved = False
        try:
            async with self.scheduler.blocked(pid):
                if fut is None:
                    approved = bool(await self.approval_handler(info))
                else:
                    try:
                        approved = await asyncio.wait_for(fut, timeout=self.config.approval_timeout)
                    except asyncio.TimeoutError:
                        approved = False
        finally:
            self._approvals.pop(aid, None)
            status = "approved" if approved else "denied"
            self.db.execute("UPDATE approvals SET status=?, decided=? WHERE id=? AND status='pending'",
                            (status, time.time(), aid))
            p = self.get(pid)
            if p and p["state"] == WAITING:
                self._update(pid, state=RUNNING)
        self.audit(pid, "approval_decided", {"id": aid, "approved": approved})
        return approved

    def decide(self, approval_id: int, approve: bool) -> bool:
        fut = self._approvals.get(approval_id)
        if fut is None or fut.done():
            return False
        fut.set_result(approve)
        return True

    def pending_approvals(self) -> list[dict[str, Any]]:
        rows = self.db.query("SELECT * FROM approvals WHERE status='pending' ORDER BY id")
        for r in rows:
            r["args"] = json.loads(r["args"])
        return rows

    # ------------------------------------------------------------------ timers (scheduled agents)
    def add_timer(self, name: str, goal: str, interval: float, profile: str = "orchestrator",
                  once: bool = False, delay: float | None = None) -> int:
        if profile not in self.profiles:
            raise KernelError(f"unknown profile '{profile}'")
        if interval <= 0 and not once:
            raise KernelError("interval must be > 0 for repeating timers")
        next_run = time.time() + (delay if delay is not None else interval)
        return int(self.db.execute(
            "INSERT INTO timers(name, profile, goal, interval, next_run, once) VALUES (?,?,?,?,?,?)",
            (name, profile, goal, interval, next_run, int(once)),
        ).lastrowid)

    def remove_timer(self, timer_id: int) -> bool:
        return self.db.execute("DELETE FROM timers WHERE id = ?", (timer_id,)).rowcount > 0

    def timers(self) -> list[dict[str, Any]]:
        return self.db.query("SELECT * FROM timers ORDER BY id")

    def fire_due_timers(self, now: float | None = None) -> list[int]:
        now = now or time.time()
        spawned = []
        for t in self.db.query("SELECT * FROM timers WHERE enabled = 1 AND next_run <= ?", (now,)):
            try:
                spawned.append(self.spawn(t["goal"], t["profile"]))
                self.audit(spawned[-1], "timer_fired", {"timer": t["id"], "name": t["name"]})
            except KernelError as e:
                self.audit(None, "timer_error", {"timer": t["id"], "error": str(e)})
            if t["once"]:
                self.db.execute("UPDATE timers SET enabled = 0 WHERE id = ?", (t["id"],))
            else:
                self.db.execute("UPDATE timers SET next_run = ? WHERE id = ?", (now + t["interval"], t["id"]))
        return spawned

    async def _timer_loop(self) -> None:
        while True:
            try:
                self.fire_due_timers()
            except Exception:  # pragma: no cover
                log.exception("timer loop error")
            await asyncio.sleep(1.0)

    # ------------------------------------------------------------------ audit log / events
    def audit(self, pid: int | None, kind: str, data: dict[str, Any]) -> None:
        entry = {"ts": time.time(), "pid": pid, "kind": kind, "data": data}
        self.db.execute("INSERT INTO audit(ts, pid, kind, data) VALUES (?,?,?,?)",
                        (entry["ts"], pid, kind, json.dumps(data, ensure_ascii=False, default=str)))
        for cb in list(self._subscribers):
            try:
                cb(entry)
            except Exception:  # pragma: no cover
                log.exception("subscriber error")

    def subscribe(self, callback: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        self._subscribers.append(callback)
        return lambda: self._subscribers.remove(callback)

    def logs(self, pid: int | None = None, limit: int = 200, after_id: int = 0) -> list[dict[str, Any]]:
        if pid is None:
            rows = self.db.query("SELECT * FROM audit WHERE id > ? ORDER BY id DESC LIMIT ?", (after_id, limit))
        else:
            rows = self.db.query("SELECT * FROM audit WHERE pid = ? AND id > ? ORDER BY id DESC LIMIT ?",
                                 (pid, after_id, limit))
        for r in rows:
            r["data"] = json.loads(r["data"])
        return rows[::-1]

    def stats(self) -> dict[str, Any]:
        counts = {r["state"]: r["n"] for r in self.db.query("SELECT state, COUNT(*) AS n FROM processes GROUP BY state")}
        usage = self.db.one(
            "SELECT COALESCE(SUM(json_extract(data,'$.input')),0) AS input, "
            "COALESCE(SUM(json_extract(data,'$.output')),0) AS output FROM audit WHERE kind='model_call'"
        )
        return {
            "processes": counts,
            "running_slots": len(self.scheduler.running),
            "max_concurrent": self.scheduler.max_concurrent,
            "pending_approvals": len(self._approvals),
            "tokens": usage,
            "model": self.config.model,
        }


def _clip(obj: Any, n: int) -> Any:
    s = json.dumps(obj, ensure_ascii=False, default=str)
    return obj if len(s) <= n else s[:n] + "...[clipped]"
