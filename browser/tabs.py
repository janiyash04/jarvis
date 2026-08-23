"""Thread-safe browser tab and active-tab model."""

from dataclasses import replace
from datetime import datetime, timezone
import threading

from .models import BrowserTab


class TabRegistry:
    def __init__(self) -> None:
        self._tabs: dict[str, BrowserTab] = {}
        self._active: str | None = None
        self._lock = threading.RLock()

    def upsert(self, tab: BrowserTab) -> BrowserTab:
        with self._lock:
            if tab.active:
                for tab_id, existing in tuple(self._tabs.items()):
                    if tab_id != tab.tab_id and existing.active:
                        self._tabs[tab_id] = replace(existing, active=False, updated_at=datetime.now(timezone.utc))
                self._active = tab.tab_id
            self._tabs[tab.tab_id] = tab
            return tab

    def get(self, tab_id: str) -> BrowserTab | None:
        with self._lock:
            return self._tabs.get(tab_id)

    def active(self) -> BrowserTab | None:
        with self._lock:
            return self._tabs.get(self._active) if self._active else None

    def list(self) -> tuple[BrowserTab, ...]:
        with self._lock:
            return tuple(self._tabs.values())

    def set_active(self, tab_id: str) -> BrowserTab | None:
        with self._lock:
            target = self._tabs.get(tab_id)
            if target is None:
                return None
            for current_id, current in tuple(self._tabs.items()):
                self._tabs[current_id] = replace(
                    current,
                    active=current_id == tab_id,
                    updated_at=datetime.now(timezone.utc),
                )
            self._active = tab_id
            return self._tabs[tab_id]

    def close(self, tab_id: str) -> BrowserTab | None:
        with self._lock:
            removed = self._tabs.pop(tab_id, None)
            if self._active == tab_id:
                self._active = next(iter(self._tabs), None)
                if self._active:
                    current = self._tabs[self._active]
                    self._tabs[self._active] = replace(current, active=True)
            return removed
