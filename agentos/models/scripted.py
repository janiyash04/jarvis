"""Deterministic model for tests and offline demos."""
from __future__ import annotations

from typing import Any, Callable

from .base import ModelResponse, ToolCall

Step = ModelResponse | Callable[[list[dict[str, Any]]], ModelResponse]


class ScriptedModel:
    """Replays a list of responses (or functions of the message history), one per call."""

    def __init__(self, steps: list[Step], name: str = "scripted"):
        self.steps = list(steps)
        self.name = name
        self.calls: list[list[dict[str, Any]]] = []

    async def complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelResponse:
        self.calls.append(list(messages))
        if not self.steps:
            return ModelResponse(text="(script exhausted)")
        step = self.steps.pop(0)
        return step(messages) if callable(step) else step


def call(name: str, **args: Any) -> ModelResponse:
    """Shorthand: a response containing one tool call."""
    return ModelResponse(tool_calls=[ToolCall(id=f"c_{name}", name=name, args=args)])


class EchoModel:
    """Offline demo model: finishes immediately, echoing the goal."""

    name = "echo"

    async def complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelResponse:
        goal = messages[0].get("content", "") if messages else ""
        return ModelResponse(tool_calls=[ToolCall(id="echo", name="finish", args={"result": f"echo: {goal[:500]}"})])
