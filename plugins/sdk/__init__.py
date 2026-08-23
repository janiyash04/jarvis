"""Stable author-facing surface for local JARVIS plugins."""

from .context import PluginContext
from .event import EventDelivery, PluginEventBus, subscribe
from .plugin import JarvisPlugin
from .settings import PluginSettings, SettingDefinition
from .storage import PluginStorage
from .tool import PluginToolRegistry, plugin_tool
from .widget import PluginWidgetRegistry, WidgetDefinition

__all__ = [
    "EventDelivery",
    "JarvisPlugin",
    "PluginContext",
    "PluginEventBus",
    "PluginSettings",
    "PluginStorage",
    "PluginToolRegistry",
    "PluginWidgetRegistry",
    "SettingDefinition",
    "WidgetDefinition",
    "plugin_tool",
    "subscribe",
]
