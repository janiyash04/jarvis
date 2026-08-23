"""Plugin tool declaration and registration through the core Tool Registry."""

import asyncio
from dataclasses import dataclass
import inspect
from typing import get_origin

from core import Result, ResultStatus
from tools import PermissionLevel, ToolMetadata, ToolRegistry, VerificationStrategy

from plugins.errors import PluginPermissionError
from plugins.models import PluginPermission
from plugins.permissions import ensure_tool_permission


@dataclass(frozen=True)
class PluginToolSpec:
    name: str
    description: str
    permission: PermissionLevel
    confirmation_required: bool
    timeout_seconds: float
    verification: VerificationStrategy
    cancellation_supported: bool
    required_permissions: tuple[PluginPermission, ...]


def plugin_tool(
    *,
    name: str,
    description: str,
    permission_level: str = "SAFE",
    confirmation_required: bool = False,
    timeout_seconds: float = 30.0,
    verification: str = "return_value",
    cancellation_supported: bool = False,
    required_permissions: tuple[str, ...] = (),
):
    """Marks a method for registration when its plugin is enabled."""
    try:
        permission = PermissionLevel(permission_level.strip().lower())
        verification_strategy = VerificationStrategy(verification.strip().lower())
        granular = tuple(PluginPermission(value) for value in required_permissions)
    except ValueError as exc:
        raise ValueError(f"Invalid plugin tool declaration: {exc}") from exc
    if not name or "." not in name:
        raise ValueError("Plugin tool names must be namespaced")
    if timeout_seconds <= 0:
        raise ValueError("Plugin tool timeout must be positive")
    spec = PluginToolSpec(
        name, description, permission, confirmation_required, timeout_seconds,
        verification_strategy, cancellation_supported, granular,
    )

    def decorate(function):
        setattr(function, "__jarvis_plugin_tool__", spec)
        return function

    return decorate


def _json_type(annotation: object) -> str:
    origin = get_origin(annotation)
    if annotation is str:
        return "string"
    if annotation is bool:
        return "boolean"
    if annotation is int:
        return "integer"
    if annotation is float:
        return "number"
    if origin in {list, tuple, set}:
        return "array"
    return "object"


def _input_schema(function) -> dict[str, object]:
    properties: dict[str, object] = {}
    required: list[str] = []
    for name, parameter in inspect.signature(function).parameters.items():
        if name == "self":
            continue
        properties[name] = {"type": _json_type(parameter.annotation)}
        if parameter.default is inspect.Parameter.empty:
            required.append(name)
    return {"type": "object", "properties": properties, "required": required}


def adapt_plugin_result(value: object) -> Result:
    if isinstance(value, Result):
        return value
    if not isinstance(value, dict):
        return Result.failed(
            "Plugin tool returned a non-structured result.",
            error_code="PLUGIN_RESULT_INVALID",
        )
    try:
        raw_status = str(value["status"]).strip().lower()
        status = ResultStatus(raw_status)
        message = str(value["message"]).strip()
        data = value.get("data", {})
        if not message or not isinstance(data, dict):
            raise ValueError
    except (KeyError, ValueError, TypeError):
        return Result.failed(
            "Plugin tool returned an invalid structured result.",
            error_code="PLUGIN_RESULT_INVALID",
        )
    return Result(
        status=status,
        message=message,
        data=data,
        error_code=str(value["error_code"]) if value.get("error_code") else None,
        error_details=str(value["error_details"]) if value.get("error_details") else None,
    )


class PluginToolRegistry:
    def __init__(
        self,
        plugin_id: str,
        core_registry: ToolRegistry,
        *,
        declared_tools: tuple[str, ...],
        approved_permissions: frozenset[PluginPermission],
    ):
        self.plugin_id = plugin_id
        self._core = core_registry
        self._declared = frozenset(declared_tools)
        self._approved = approved_permissions
        self._registered: set[str] = set()

    def register(self, function) -> str:
        spec = getattr(function, "__jarvis_plugin_tool__", None)
        if not isinstance(spec, PluginToolSpec):
            raise ValueError("Plugin tool must use @plugin_tool")
        if spec.name not in self._declared:
            raise PluginPermissionError(f"Tool is not declared in the manifest: {spec.name}")
        missing = set(spec.required_permissions).difference(self._approved)
        if missing:
            raise PluginPermissionError("Plugin tool requires an unapproved granular permission")
        ensure_tool_permission(spec.permission, self._approved)

        def invoke(**arguments):
            result = function(**arguments)
            if inspect.isawaitable(result):
                return asyncio.run(result)
            return result

        metadata = ToolMetadata(
            name=spec.name,
            description=spec.description,
            input_schema=_input_schema(function),
            output_schema={"type": "object", "required": ["status", "message", "data"]},
            permission=spec.permission,
            destructive=spec.permission is PermissionLevel.DESTRUCTIVE,
            requires_confirmation=spec.confirmation_required,
            timeout_seconds=spec.timeout_seconds,
            verification_strategy=spec.verification,
            owner=f"plugin:{self.plugin_id}",
            cancellation_supported=spec.cancellation_supported,
        )
        self._core.register(metadata, invoke, result_adapter=adapt_plugin_result)
        self._registered.add(spec.name)
        return spec.name

    def unregister_all(self) -> None:
        for name in tuple(self._registered):
            self._core.unregister(name)
        self._registered.clear()

    @property
    def registered(self) -> frozenset[str]:
        return frozenset(self._registered)
