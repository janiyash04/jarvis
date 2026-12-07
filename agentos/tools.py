"""Tool ("system call") registry with JSON schemas and risk levels."""
from __future__ import annotations

import inspect
import types
import typing
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

SAFE = "safe"
APPROVAL = "approval"  # needs a human yes before it runs

_PY_TO_JSON = {str: "string", int: "integer", float: "number", bool: "boolean", list: "array", dict: "object"}


@dataclass
class ToolContext:
    kernel: Any
    pid: int
    profile: str


@dataclass
class Tool:
    name: str
    description: str
    func: Callable[..., Any | Awaitable[Any]]
    parameters: dict[str, Any] = field(default_factory=dict)
    risk: str = SAFE
    long_running: bool = False  # exempt from the kernel's per-tool timeout (e.g. waiting on child agents)
    safe_in_sandbox: bool = False  # skip approval when the Docker sandbox is active

    def schema(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}

    async def __call__(self, ctx: ToolContext, args: dict[str, Any]) -> Any:
        out = self.func(ctx, **args)
        if inspect.isawaitable(out):
            out = await out
        return out


def schema_from_signature(func: Callable[..., Any]) -> dict[str, Any]:
    """Build a JSON schema from a tool function's signature (first arg is ctx)."""
    sig = inspect.signature(func)
    try:
        hints = typing.get_type_hints(func)
    except Exception:
        hints = {}
    props: dict[str, Any] = {}
    required: list[str] = []
    for i, (name, p) in enumerate(sig.parameters.items()):
        if i == 0:
            continue  # ctx
        ann = hints.get(name, str)
        origin = typing.get_origin(ann) or ann
        if origin is typing.Union or origin is types.UnionType:  # Optional[X] / X | None
            args = [a for a in typing.get_args(ann) if a is not type(None)]
            origin = (typing.get_origin(args[0]) or args[0]) if args else str
        jtype = _PY_TO_JSON.get(origin, "string")
        prop: dict[str, Any] = {"type": jtype}
        if jtype == "array":
            prop["items"] = {"type": "string"}
        props[name] = prop
        if p.default is inspect.Parameter.empty:
            required.append(name)
        else:
            prop["description"] = f"default: {p.default!r}"
    schema: dict[str, Any] = {"type": "object", "properties": props}
    if required:
        schema["required"] = required
    return schema


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> Tool:
        self._tools[tool.name] = tool
        return tool

    def tool(self, name: str | None = None, risk: str = SAFE, description: str | None = None,
             long_running: bool = False, safe_in_sandbox: bool = False):
        """Decorator: @registry.tool(risk=APPROVAL) def my_tool(ctx, x: str) -> str: '''doc'''"""

        def deco(func: Callable[..., Any]) -> Callable[..., Any]:
            self.register(
                Tool(
                    name=name or func.__name__,
                    description=(description or inspect.getdoc(func) or func.__name__).strip(),
                    func=func,
                    parameters=schema_from_signature(func),
                    risk=risk,
                    long_running=long_running,
                    safe_in_sandbox=safe_in_sandbox,
                )
            )
            return func

        return deco

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools)

    def schemas(self, names: list[str] | None = None) -> list[dict[str, Any]]:
        selected = self._tools.values() if names is None else [self._tools[n] for n in names if n in self._tools]
        return [t.schema() for t in selected]

    def validate(self, name: str, args: dict[str, Any]) -> str | None:
        """Return an error string if args don't satisfy the schema, else None."""
        tool = self._tools.get(name)
        if tool is None:
            return f"unknown tool '{name}'"
        if not isinstance(args, dict):
            return "arguments must be an object"
        props = tool.parameters.get("properties", {})
        for req in tool.parameters.get("required", []):
            if req not in args:
                return f"missing required argument '{req}'"
        for k in args:
            if k not in props:
                return f"unexpected argument '{k}' (allowed: {', '.join(props) or 'none'})"
        return None
