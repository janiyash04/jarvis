"""Validate recorded actions against live Tool Registry contracts."""

import json

from security import SecretRedactor
from tools import ToolMetadata, ToolRegistry

from .models import RoutineStep


_PYTHON_TYPES = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "object": dict,
    "array": list,
}


class StepValidator:
    def __init__(self, registry: ToolRegistry, redactor: SecretRedactor | None = None):
        self.registry = registry
        self.redactor = redactor or SecretRedactor()

    def validate(self, step: RoutineStep) -> ToolMetadata:
        metadata = self.registry.metadata(step.tool_name)
        try:
            encoded = json.dumps(step.arguments, sort_keys=True)
        except (TypeError, ValueError) as exc:
            raise ValueError("Routine arguments must be JSON-serializable") from exc
        if self.redactor.redact(encoded).redaction_count:
            raise ValueError("Routine steps cannot persist secrets")
        schema = metadata.input_schema
        required = set(schema.get("required", []))
        properties = schema.get("properties", {})
        if not isinstance(properties, dict):
            raise ValueError("Tool input schema is invalid")
        missing = required.difference(step.arguments)
        if missing:
            raise ValueError(f"Routine step is missing required arguments: {sorted(missing)}")
        unknown = set(step.arguments).difference(properties)
        if unknown:
            raise ValueError(f"Routine step contains unknown arguments: {sorted(unknown)}")
        for name, value in step.arguments.items():
            declaration = properties.get(name, {})
            expected = declaration.get("type") if isinstance(declaration, dict) else None
            expected_type = _PYTHON_TYPES.get(str(expected))
            if expected_type is not None and not isinstance(value, expected_type):
                raise TypeError(f"Routine argument {name} must be {expected}")
        return metadata
