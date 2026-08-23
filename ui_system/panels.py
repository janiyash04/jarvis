"""Bounded read-only data adapters for diagnostics, memory, plugins, and settings."""

from collections.abc import Callable
from copy import deepcopy

from performance.cache import TTLCache
from .settings import UISettingsStore


class PanelDataProvider:
    SUPPORTED = frozenset({"diagnostics", "memory", "plugins", "settings"})

    def __init__(
        self,
        *,
        state_manager=None,
        settings_store: UISettingsStore,
        diagnostics_provider: Callable[[], object] | None = None,
        memory_provider: Callable[[], object] | None = None,
        plugin_provider: Callable[[], object] | None = None,
    ):
        self.state_manager = state_manager
        self.settings_store = settings_store
        self._diagnostics = diagnostics_provider or self._default_diagnostics
        self._memory = memory_provider or self._default_memory
        self._plugins = plugin_provider or self._default_plugins
        # Measured repeated manifest parsing was the panel hot path. This
        # short, one-entry cache keeps reopening instant while staying fresh.
        self._cache = TTLCache[str, object](2.0, max_entries=1)

    def data_for(self, panel: str) -> object:
        if panel == "diagnostics":
            return self._diagnostics()
        if panel == "memory":
            return self._memory()
        if panel == "plugins":
            return deepcopy(self._cache.get_or_compute("plugins", self._plugins))
        if panel == "settings":
            return self.settings_store.load().as_dict()
        raise KeyError(panel)

    def invalidate(self, panel: str | None = None) -> None:
        if panel is not None and panel != "plugins":
            raise KeyError(panel)
        self._cache.invalidate(panel)

    def _default_diagnostics(self) -> object:
        state = self.state_manager.snapshot() if self.state_manager is not None else None
        if state is None:
            runtime = {"runtime": "unavailable"}
        else:
            runtime = {
                "lifecycle": state.lifecycle.value,
                "ui_mode": state.ui_mode.value,
                "voice": state.voice_state.value,
                "vision": state.vision_state.value,
                "task": state.task_state.value,
                "active_project": state.active_project,
                "state_version": state.version,
            }
        try:
            from diagnostics.runtime import get_diagnostic_service

            report = get_diagnostic_service().last_report
            runtime["self_check"] = report.as_dict() if report is not None else {"status": "not_run"}
        except Exception:
            runtime["self_check"] = {"status": "unavailable"}
        return runtime

    @staticmethod
    def _default_memory() -> object:
        from memory_system.runtime import get_manager

        return [
            {
                "id": item.identifier,
                "kind": item.kind.value,
                "title": item.title,
                "content": item.content[:240],
                "source": item.source,
                "created_at": item.created_at,
            }
            for item in get_manager().search("", limit=20)
        ]

    @staticmethod
    def _default_plugins() -> object:
        from plugins.runtime import get_plugin_manager

        manager = get_plugin_manager()
        manager.discover()
        return [
            {
                "id": record.manifest.plugin_id,
                "name": record.manifest.name,
                "version": record.manifest.version,
                "description": record.manifest.description,
                "author": record.manifest.author,
                "state": record.state.value,
                "health": record.health.status.value,
                "health_message": record.health.message,
                "permissions": [item.value for item in record.manifest.permissions],
                "approved_permissions": sorted(item.value for item in record.approved_permissions),
                "capabilities": {
                    "tools": list(record.manifest.capabilities.tools),
                    "widgets": list(record.manifest.capabilities.widgets),
                    "events": list(record.manifest.capabilities.events),
                    "background_services": list(record.manifest.capabilities.background_services),
                },
                "last_error": record.last_error,
            }
            for record in manager.list_plugins()
        ]
