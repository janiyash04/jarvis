"""Restricted capability context provided to one approved plugin."""

from dataclasses import dataclass
import logging

from plugins.models import PluginPermission

from .event import PluginEventBus
from .settings import PluginSettings
from .storage import PluginStorage
from .tool import PluginToolRegistry
from .widget import PluginWidgetRegistry


@dataclass(frozen=True)
class PluginContext:
    plugin_id: str
    logger: logging.LoggerAdapter
    event_bus: PluginEventBus
    tool_registry: PluginToolRegistry
    widget_registry: PluginWidgetRegistry
    settings: PluginSettings
    storage: PluginStorage
    permissions: frozenset[PluginPermission]
