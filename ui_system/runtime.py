"""Lazy UI preference and monitor services."""

from pathlib import Path
import threading

from .monitors import MonitorProvider
from .settings import UISettingsStore


_ROOT = Path(__file__).resolve().parent.parent
_lock = threading.Lock()
_settings: UISettingsStore | None = None
_monitors: MonitorProvider | None = None


def get_ui_settings_store() -> UISettingsStore:
    global _settings
    if _settings is None:
        with _lock:
            if _settings is None:
                _settings = UISettingsStore(_ROOT / "jarvis_ui_settings.json")
    return _settings


def get_monitor_provider() -> MonitorProvider:
    global _monitors
    if _monitors is None:
        with _lock:
            if _monitors is None:
                _monitors = MonitorProvider()
    return _monitors
