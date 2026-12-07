"""HTTP API + web dashboard (FastAPI)."""
from __future__ import annotations

import asyncio
import json
import secrets
from contextlib import asynccontextmanager
from importlib import resources
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field

from .kernel import Kernel, KernelError


class SpawnReq(BaseModel):
    goal: str = Field(min_length=1)
    profile: str = "orchestrator"
    priority: int = 5


class DecideReq(BaseModel):
    approve: bool


class TimerReq(BaseModel):
    name: str
    goal: str
    interval: float = Field(description="seconds between runs")
    profile: str = "orchestrator"
    once: bool = False
    delay: float | None = None


class MemoryReq(BaseModel):
    content: str
    tags: str = ""


def create_app(kernel: Kernel, manage_lifecycle: bool = True) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if manage_lifecycle:
            await kernel.start()
        yield
        if manage_lifecycle:
            await kernel.stop()

    app = FastAPI(title="AgentOS", version="1.0.0", lifespan=lifespan)
    token = kernel.config.api_token

    def auth(request: Request) -> None:
        if not token:
            return
        given = request.headers.get("authorization", "").removeprefix("Bearer ").strip() or request.query_params.get("token", "")
        if not secrets.compare_digest(given, token):
            raise HTTPException(401, "missing or bad token")

    api = Depends(auth)

    @app.get("/", response_class=HTMLResponse)
    def dashboard() -> str:
        return resources.files("agentos").joinpath("dashboard.html").read_text(encoding="utf-8")

    @app.get("/api/stats", dependencies=[api])
    def stats() -> dict[str, Any]:
        return kernel.stats()

    @app.get("/api/profiles", dependencies=[api])
    def profiles() -> list[dict[str, Any]]:
        return [{"name": p.name, "description": p.description, "tools": p.tools, "model": p.model,
                 "workspace": p.workspace, "review": p.review}
                for p in kernel.profiles.values()]

    @app.get("/api/tools", dependencies=[api])
    def tools() -> list[dict[str, Any]]:
        return [{**kernel.tools.get(n).schema(), "risk": kernel.tools.get(n).risk} for n in kernel.tools.names()]

    @app.post("/api/processes", dependencies=[api])
    def spawn(req: SpawnReq) -> dict[str, Any]:
        try:
            return {"pid": kernel.spawn(req.goal, req.profile, priority=req.priority)}
        except KernelError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/run", dependencies=[api])
    async def run(req: SpawnReq, timeout: float = Query(600, le=7200)) -> dict[str, Any]:
        """Spawn and wait for the result in one call (handy for JARVIS or scripts)."""
        try:
            pid = kernel.spawn(req.goal, req.profile, priority=req.priority)
        except KernelError as e:
            raise HTTPException(400, str(e))
        return await kernel.wait(pid, timeout=timeout)

    @app.get("/api/processes", dependencies=[api])
    def ps(state: str | None = None, parent: int | None = None, limit: int = 200) -> list[dict[str, Any]]:
        return kernel.ps(state=state, parent=parent, limit=limit)

    @app.get("/api/processes/{pid}", dependencies=[api])
    def get(pid: int) -> dict[str, Any]:
        proc = kernel.get(pid, with_messages=True)
        if proc is None:
            raise HTTPException(404, "no such process")
        proc["children"] = kernel.ps(parent=pid)
        return proc

    @app.get("/api/processes/{pid}/diff", dependencies=[api])
    def diff(pid: int) -> dict[str, Any]:
        """Pending changes of an agent working in a private workspace."""
        if kernel.get(pid) is None:
            raise HTTPException(404, "no such process")
        ch, text = kernel.changes(pid)
        return {"isolated": kernel.is_isolated(pid), "summary": ch.summary(), "diff": text}

    @app.post("/api/sandboxes/clean", dependencies=[api])
    def clean() -> dict[str, Any]:
        return {"cleaned": kernel.clean_sandboxes()}

    @app.post("/api/processes/{pid}/kill", dependencies=[api])
    def kill(pid: int) -> dict[str, Any]:
        return {"killed": kernel.kill(pid, reason="killed by user")}

    @app.get("/api/approvals", dependencies=[api])
    def approvals() -> list[dict[str, Any]]:
        return kernel.pending_approvals()

    @app.post("/api/approvals/{aid}", dependencies=[api])
    def decide(aid: int, req: DecideReq) -> dict[str, Any]:
        if not kernel.decide(aid, req.approve):
            raise HTTPException(404, "no pending approval with that id")
        return {"ok": True}

    @app.get("/api/logs", dependencies=[api])
    def logs(pid: int | None = None, limit: int = 200, after_id: int = 0) -> list[dict[str, Any]]:
        return kernel.logs(pid=pid, limit=limit, after_id=after_id)

    @app.get("/api/events", dependencies=[api])
    async def events(request: Request) -> StreamingResponse:
        """Server-sent events: every audit entry as it happens."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=1000)

        def push(entry: dict[str, Any]) -> None:
            try:
                queue.put_nowait(entry)
            except asyncio.QueueFull:
                pass

        unsubscribe = kernel.subscribe(push)

        async def stream():
            try:
                while not await request.is_disconnected():
                    try:
                        entry = await asyncio.wait_for(queue.get(), timeout=15)
                        yield f"data: {json.dumps(entry, default=str)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keep-alive\n\n"
            finally:
                unsubscribe()

        return StreamingResponse(stream(), media_type="text/event-stream")

    @app.get("/api/memory", dependencies=[api])
    def memory(q: str = "", k: int = 20) -> list[dict[str, Any]]:
        return kernel.memory.recall(q, k) if q else kernel.memory.recent(k)

    @app.post("/api/memory", dependencies=[api])
    def add_memory(req: MemoryReq) -> dict[str, Any]:
        return {"id": kernel.memory.remember(req.content, req.tags)}

    @app.delete("/api/memory/{mid}", dependencies=[api])
    def forget(mid: int) -> dict[str, Any]:
        return {"deleted": kernel.memory.forget(mid)}

    @app.get("/api/timers", dependencies=[api])
    def timers() -> list[dict[str, Any]]:
        return kernel.timers()

    @app.post("/api/timers", dependencies=[api])
    def add_timer(req: TimerReq) -> dict[str, Any]:
        try:
            return {"id": kernel.add_timer(req.name, req.goal, req.interval, req.profile, req.once, req.delay)}
        except KernelError as e:
            raise HTTPException(400, str(e))

    @app.delete("/api/timers/{tid}", dependencies=[api])
    def remove_timer(tid: int) -> dict[str, Any]:
        return {"deleted": kernel.remove_timer(tid)}

    @app.get("/api/files", dependencies=[api])
    def files(path: str = ".") -> list[str]:
        try:
            return kernel.workspace.list(path)
        except (PermissionError, FileNotFoundError) as e:
            raise HTTPException(400, str(e))

    @app.get("/api/files/read", dependencies=[api])
    def read_file(path: str) -> dict[str, str]:
        try:
            return {"path": path, "content": kernel.workspace.read(path)}
        except (PermissionError, FileNotFoundError) as e:
            raise HTTPException(400, str(e))

    return app
