"""Typed contracts for the local JARVIS plugin system."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any


class PluginPermission(str, Enum):
    NETWORK = "NETWORK"
    EXTERNAL_SERVICE = "EXTERNAL_SERVICE"
    FILE_READ = "FILE_READ"
    FILE_WRITE = "FILE_WRITE"
    CLIPBOARD_READ = "CLIPBOARD_READ"
    CLIPBOARD_WRITE = "CLIPBOARD_WRITE"
    CAMERA = "CAMERA"
    MICROPHONE = "MICROPHONE"
    SCREEN_CAPTURE = "SCREEN_CAPTURE"
    NOTIFICATIONS = "NOTIFICATIONS"
    MEDIA_CONTROL = "MEDIA_CONTROL"
    WINDOW_CONTROL = "WINDOW_CONTROL"
    MOUSE_CONTROL = "MOUSE_CONTROL"
    KEYBOARD_CONTROL = "KEYBOARD_CONTROL"
    MEMORY_READ = "MEMORY_READ"
    MEMORY_WRITE_CANDIDATE = "MEMORY_WRITE_CANDIDATE"
    BACKGROUND_SERVICE = "BACKGROUND_SERVICE"
    WIDGET = "WIDGET"
    AI_PROVIDER = "AI_PROVIDER"
    ADMINISTRATIVE = "ADMINISTRATIVE"


class PluginLifecycleState(str, Enum):
    DISCOVERED = "discovered"
    VALIDATING = "validating"
    INCOMPATIBLE = "incompatible"
    INSTALLING = "installing"
    INSTALLED = "installed"
    LOADING = "loading"
    LOADED = "loaded"
    ENABLING = "enabling"
    ACTIVE = "active"
    DISABLING = "disabling"
    DISABLED = "disabled"
    ERROR = "error"
    UNINSTALLING = "uninstalling"
    REMOVED = "removed"


class PluginHealthStatus(str, Enum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    UNKNOWN = "unknown"


class DataRetention(str, Enum):
    KEEP_DATA = "keep_data"
    DELETE_DATA = "delete_data"


@dataclass(frozen=True)
class JarvisCompatibility:
    minimum_version: str
    maximum_version: str | None = None


@dataclass(frozen=True)
class PythonCompatibility:
    minimum_version: str
    dependencies: tuple[str, ...] = ()


@dataclass(frozen=True)
class PluginCapabilities:
    tools: tuple[str, ...] = ()
    widgets: tuple[str, ...] = ()
    events: tuple[str, ...] = ()
    background_services: tuple[str, ...] = ()


@dataclass(frozen=True)
class PluginManifest:
    schema_version: int
    plugin_id: str
    name: str
    version: str
    description: str
    author: str
    entrypoint: str
    jarvis: JarvisCompatibility
    python: PythonCompatibility
    permissions: tuple[PluginPermission, ...]
    capabilities: PluginCapabilities
    settings_schema: str | None = None


@dataclass(frozen=True)
class PluginHealth:
    status: PluginHealthStatus
    message: str
    checked_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    details: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class CompatibilityResult:
    compatible: bool
    reason: str


@dataclass
class PluginRecord:
    manifest: PluginManifest
    root: Path
    state: PluginLifecycleState
    approved_permissions: frozenset[PluginPermission] = frozenset()
    health: PluginHealth = field(
        default_factory=lambda: PluginHealth(PluginHealthStatus.UNKNOWN, "Not checked")
    )
    last_error: str | None = None
    instance: Any = None
    context: Any = None
    module_names: tuple[str, ...] = ()
