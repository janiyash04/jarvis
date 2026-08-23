"""Small atomic settings store for UI-only preferences."""

from dataclasses import replace
import json
import os
from pathlib import Path
import threading

from .models import UISettings


_CORNERS = {"top-left", "top-right", "bottom-left", "bottom-right"}


class UISettingsStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def load(self) -> UISettings:
        with self._lock:
            if not self.path.is_file():
                return UISettings()
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError
                settings = UISettings(
                    reduced_motion=bool(data.get("reduced_motion", False)),
                    animation_intensity=float(data.get("animation_intensity", 1.0)),
                    orb_corner=str(data.get("orb_corner", "bottom-right")),
                    orb_size=int(data.get("orb_size", 300)),
                    dashboard_monitor=str(data.get("dashboard_monitor", "primary")),
                    widget_monitor=str(data.get("widget_monitor", "primary")),
                    theme=str(data.get("theme", "hud-dark")),
                )
                self._validate(settings)
                return settings
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                return UISettings()

    def update(self, **changes: object) -> UISettings:
        with self._lock:
            current = self.load()
            unknown = set(changes).difference(current.as_dict())
            if unknown:
                raise KeyError(f"Unknown UI settings: {sorted(unknown)}")
            updated = replace(current, **changes)
            self._validate(updated)
            encoded = json.dumps(updated.as_dict(), indent=2, sort_keys=True)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix(".tmp")
            temporary.write_text(encoded, encoding="utf-8")
            os.replace(temporary, self.path)
            return updated

    @staticmethod
    def _validate(settings: UISettings) -> None:
        if not isinstance(settings.reduced_motion, bool):
            raise TypeError("reduced_motion must be a boolean")
        if not 0.0 <= float(settings.animation_intensity) <= 1.0:
            raise ValueError("animation_intensity must be between 0 and 1")
        if settings.orb_corner not in _CORNERS:
            raise ValueError("orb_corner must name a screen corner")
        if not 160 <= int(settings.orb_size) <= 600:
            raise ValueError("orb_size must be between 160 and 600")
        if not settings.dashboard_monitor or not settings.widget_monitor:
            raise ValueError("monitor preference cannot be empty")
        if settings.theme not in {"hud-dark", "high-contrast"}:
            raise ValueError("Unsupported UI theme")
