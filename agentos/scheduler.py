"""Priority scheduler with a concurrency cap ("CPU slots") and per-model rate limiting."""
from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from typing import AsyncIterator, Awaitable, Callable


class RateLimiter:
    """Spaces requests per key so a free-tier API quota (requests/minute) is never exceeded."""

    def __init__(self, requests_per_minute: int):
        self.interval = 60.0 / requests_per_minute if requests_per_minute > 0 else 0.0
        self._next: dict[str, float] = {}
        self._lock = asyncio.Lock()

    async def acquire(self, key: str) -> None:
        if self.interval <= 0:
            return
        async with self._lock:
            now = time.monotonic()
            slot = max(now, self._next.get(key, 0.0))
            self._next[key] = slot + self.interval
        delay = slot - now
        if delay > 0:
            await asyncio.sleep(delay)


class Scheduler:
    """Runs queued processes, at most `max_concurrent` at a time, lowest priority number first.

    A process that blocks (waiting for a child agent or a human approval) gives up its slot
    via `blocked(pid)` so waiting parents can never starve their own children.
    """

    def __init__(self, max_concurrent: int, runner: Callable[[int], Awaitable[None]]):
        self.max_concurrent = max(1, max_concurrent)
        self.runner = runner
        self.queue: asyncio.PriorityQueue[tuple[int, int, int]] = asyncio.PriorityQueue()
        self.sem = asyncio.Semaphore(self.max_concurrent)
        self.tasks: dict[int, asyncio.Task[None]] = {}
        self._holding: dict[int, bool] = {}
        self._seq = 0
        self._loop_task: asyncio.Task[None] | None = None

    def submit(self, pid: int, priority: int = 5) -> None:
        self._seq += 1
        self.queue.put_nowait((priority, self._seq, pid))

    def start(self) -> None:
        if self._loop_task is None:
            self._loop_task = asyncio.create_task(self._loop(), name="agentos-scheduler")

    async def stop(self) -> None:
        if self._loop_task:
            self._loop_task.cancel()
            await asyncio.gather(self._loop_task, return_exceptions=True)
            self._loop_task = None
        tasks = list(self.tasks.values())
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            _, _, pid = await self.queue.get()
            if pid in self.tasks:
                continue
            await self.sem.acquire()
            self._holding[pid] = True
            self.tasks[pid] = asyncio.create_task(self._run(pid), name=f"agent-{pid}")

    async def _run(self, pid: int) -> None:
        try:
            await self.runner(pid)
        finally:
            self.tasks.pop(pid, None)
            if self._holding.pop(pid, False):
                self.sem.release()

    @asynccontextmanager
    async def blocked(self, pid: int | None) -> AsyncIterator[None]:
        if pid is None or not self._holding.get(pid):
            yield
            return
        self._holding[pid] = False
        self.sem.release()
        try:
            yield
        finally:
            task = asyncio.current_task()
            if not (task and task.cancelling()):  # a killed process doesn't need its slot back
                await self.sem.acquire()
                self._holding[pid] = True

    def cancel(self, pid: int) -> bool:
        task = self.tasks.get(pid)
        if task and not task.done():
            task.cancel()
            return True
        return False

    @property
    def running(self) -> list[int]:
        return [pid for pid, holding in self._holding.items() if holding]
