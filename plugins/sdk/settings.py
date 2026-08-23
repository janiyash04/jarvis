"""Validated plugin settings that refuse plaintext secrets."""

from dataclasses import dataclass
from typing import Callable

from security import SecretRedactor

from .storage import PluginStorage


@dataclass(frozen=True)
class SettingDefinition:
    value_type: type
    default: object
    description: str
    sensitive: bool = False
    restart_required: bool = False
    validator: Callable[[object], bool] | None = None


class PluginSettings:
    def __init__(self, storage: PluginStorage, definitions: dict[str, SettingDefinition] | None = None):
        self._storage = storage
        self._definitions = dict(definitions or {})
        self._redactor = SecretRedactor()

    def get(self, key: str) -> object | None:
        value = self._storage.get(key)
        if value is not None:
            return value
        definition = self._definitions.get(key)
        return definition.default if definition else None

    def set(self, key: str, value: object) -> None:
        definition = self._definitions.get(key)
        if definition is None:
            raise KeyError(f"Setting is not declared: {key}")
        if not isinstance(value, definition.value_type):
            raise TypeError(f"Setting {key} must be {definition.value_type.__name__}")
        if definition.validator is not None and not definition.validator(value):
            raise ValueError(f"Setting {key} failed validation")
        if self._redactor.redact(value).redaction_count:
            raise ValueError("Secrets cannot be stored in plaintext plugin settings")
        self._storage.set(key, value)

    def clear(self) -> None:
        self._storage.clear()
