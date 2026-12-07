from __future__ import annotations

import asyncio
from typing import Any, Callable

import pytest

from agentos import Config, Kernel
from agentos.models import ModelResponse, ToolCall
import agentos.agent as agent_mod


def tc(name: str, _id: str | None = None, **args: Any) -> ToolCall:
    return ToolCall(id=_id or f"{name}-{abs(hash(str(args))) % 10**6}", name=name, args=args)


def resp(*calls: ToolCall, text: str = "") -> ModelResponse:
    return ModelResponse(text=text, tool_calls=list(calls))


class RouterModel:
    """Test model: picks a behaviour from the goal (first message) and the number of turns so far.

    `routes` maps a substring of the goal to a list of responses (or callables of messages)."""

    name = "router"

    def __init__(self, routes: dict[str, list[Any]]):
        self.routes = routes
        self.calls = 0

    async def complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelResponse:
        self.calls += 1
        goal = messages[0]["content"]
        turn = sum(1 for m in messages if m["role"] == "assistant")
        for key, script in self.routes.items():
            if key in goal:
                step = script[min(turn, len(script) - 1)]
                return step(messages) if callable(step) else step
        return resp(tc("finish", result="no route"))


@pytest.fixture(autouse=True)
def _fast_backoff(monkeypatch):
    monkeypatch.setattr(agent_mod, "BACKOFF_BASE", 0.0)


@pytest.fixture
def config(tmp_path) -> Config:
    return Config(home=tmp_path / "home", model="test/router", requests_per_minute=0,
                  max_concurrent=2, auto_approve=set(), approval_timeout=5)


@pytest.fixture
def make_kernel(config) -> Callable[..., Kernel]:
    def _make(model: Any, **kw: Any) -> Kernel:
        cfg = kw.pop("config", config)
        return Kernel(cfg, model_factory=lambda spec: model, **kw)
    return _make


async def wait_for(pred: Callable[[], bool], timeout: float = 5.0) -> None:
    end = asyncio.get_running_loop().time() + timeout
    while not pred():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)
