"""Declarative plugin widgets; no privileged native bridge is exposed."""

from dataclasses import dataclass
from pathlib import Path
import threading

from plugins.errors import PluginPermissionError
from plugins.models import PluginPermission


@dataclass(frozen=True)
class WidgetDefinition:
    widget_type: str
    title: str
    default_size: tuple[int, int]
    minimum_size: tuple[int, int]
    maximum_size: tuple[int, int]
    data_schema: dict[str, object]
    frontend_entrypoint: str
    supports_pinning: bool = True
    requires_full_dashboard: bool = False


class WidgetRegistry:
    def __init__(self):
        self._widgets: dict[str, tuple[str, WidgetDefinition]] = {}
        self._lock = threading.RLock()

    def register(self, plugin_id: str, definition: WidgetDefinition) -> None:
        with self._lock:
            if definition.widget_type in self._widgets:
                raise ValueError(f"Widget is already registered: {definition.widget_type}")
            self._widgets[definition.widget_type] = (plugin_id, definition)

    def unregister_plugin(self, plugin_id: str) -> None:
        with self._lock:
            for name in tuple(self._widgets):
                if self._widgets[name][0] == plugin_id:
                    del self._widgets[name]

    def list_widgets(self) -> tuple[WidgetDefinition, ...]:
        with self._lock:
            return tuple(value[1] for value in self._widgets.values())


class PluginWidgetRegistry:
    def __init__(
        self,
        plugin_id: str,
        root: Path,
        registry: WidgetRegistry,
        *,
        declared_widgets: tuple[str, ...],
        approved_permissions: frozenset[PluginPermission],
    ):
        self.plugin_id = plugin_id
        self._root = root.resolve()
        self._registry = registry
        self._declared = frozenset(declared_widgets)
        self._approved = approved_permissions

    def register(self, definition: WidgetDefinition) -> str:
        if PluginPermission.WIDGET not in self._approved:
            raise PluginPermissionError("Widget registration requires the WIDGET permission")
        if definition.widget_type not in self._declared:
            raise PluginPermissionError("Widget is not declared in the manifest")
        entry = Path(definition.frontend_entrypoint)
        if entry.is_absolute() or ".." in entry.parts or entry.suffix.lower() != ".html":
            raise PluginPermissionError("Widget entrypoint must be a local relative HTML file")
        resolved = (self._root / entry).resolve()
        try:
            resolved.relative_to(self._root)
        except ValueError as exc:
            raise PluginPermissionError("Widget entrypoint leaves the plugin directory") from exc
        if not resolved.is_file():
            raise PluginPermissionError("Widget entrypoint does not exist")
        self._registry.register(self.plugin_id, definition)
        return definition.widget_type

    def unregister_all(self) -> None:
        self._registry.unregister_plugin(self.plugin_id)
