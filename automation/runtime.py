"""Lazy automation runtime backed by the core Tool Registry."""

from pathlib import Path
import threading

from tools.priority import priority_registry

from .manager import AutomationManager
from .store import AutomationStore


_DB_PATH = Path(__file__).resolve().parent.parent / "jarvis_automation.db"
_lock = threading.Lock()
_manager: AutomationManager | None = None


def _confirmation_provider(metadata, arguments):
    import voice
    from security.runtime import confirmation_manager
    from security.permissions import PermissionEngine

    target = PermissionEngine.target_for(arguments)
    if not voice.confirm(
        f"The routine wants to run {metadata.name} on {target}. Do you want me to continue?"
    ):
        return None
    return confirmation_manager.issue(
        action=metadata.name,
        target=target,
        arguments=arguments,
    )


def get_automation_manager() -> AutomationManager:
    global _manager
    if _manager is None:
        with _lock:
            if _manager is None:
                _manager = AutomationManager(
                    priority_registry,
                    AutomationStore(_DB_PATH),
                    confirmation_provider=_confirmation_provider,
                )
    return _manager
