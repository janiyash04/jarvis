"""Lazy plugin manager wired to core security and tool registration."""

from pathlib import Path
import threading

from security.runtime import permission_engine
from tools.priority import priority_registry

from .registry import PluginManager


_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_lock = threading.Lock()
_manager: PluginManager | None = None


def get_plugin_manager() -> PluginManager:
    global _manager
    if _manager is None:
        with _lock:
            if _manager is None:
                _manager = PluginManager(
                    tool_registry=priority_registry,
                    permission_engine=permission_engine,
                    storage_root=_PROJECT_ROOT / "storage" / "plugins",
                    installed_roots=(Path(__file__).resolve().parent / "installed",),
                )
    return _manager
