"""Stateful desktop mocks that never touch the user's real computer."""

from __future__ import annotations

from pathlib import Path
import threading

from .models import ApplicationRecord, WindowInfo


class MockWindowBackend:
    def __init__(self) -> None:
        self.windows: dict[int, WindowInfo] = {}
        self.active_handle: int | None = None
        self.focus_allowed = True
        self.focus_calls: list[int] = []

    def add(self, window: WindowInfo) -> None:
        self.windows[window.handle] = window
        if window.active:
            self.active_handle = window.handle

    def list_windows(self) -> list[WindowInfo]:
        return [
            WindowInfo(**{**window.__dict__, "active": handle == self.active_handle})
            for handle, window in self.windows.items()
        ]

    def active_window(self) -> WindowInfo | None:
        if self.active_handle is None:
            return None
        window = self.windows.get(self.active_handle)
        return WindowInfo(**{**window.__dict__, "active": True}) if window else None

    def focus(self, handle: int) -> bool:
        self.focus_calls.append(handle)
        if not self.focus_allowed or handle not in self.windows:
            return False
        self.active_handle = handle
        return True


class MockApplicationBackend:
    def __init__(self, windows: MockWindowBackend | None = None) -> None:
        self.windows = windows
        self.launches: list[ApplicationRecord] = []
        self.next_pid = 100
        self.create_window = True
        self.fail = False

    def launch(self, record: ApplicationRecord) -> int | None:
        if self.fail:
            raise RuntimeError("mock launch failed")
        self.launches.append(record)
        pid = self.next_pid
        self.next_pid += 1
        if self.windows is not None and self.create_window:
            self.windows.add(WindowInfo(pid + 1000, pid, record.display_name, active=False))
        return pid


class MockInputBackend:
    def __init__(self) -> None:
        self.width = 1920
        self.height = 1080
        self.x = 0
        self.y = 0
        self.typed = ""
        self.moves: list[tuple[int, int]] = []
        self.clicks: list[dict] = []
        self.keys: list[tuple[str, ...]] = []
        self.releases = 0
        self.on_write = None

    def screen_size(self): return self.width, self.height
    def position(self): return self.x, self.y
    def move_to(self, x, y, duration=0):
        self.x, self.y = x, y
        self.moves.append((x, y))
    def click(self, **kwargs): self.clicks.append(kwargs)
    def drag_to(self, x, y, duration, button): self.move_to(x, y)
    def scroll(self, amount): self.keys.append(("scroll", str(amount)))
    def write(self, text, interval=0):
        self.typed += text
        if self.on_write:
            self.on_write(text)
    def press(self, key): self.keys.append((key,))
    def hotkey(self, *keys): self.keys.append(tuple(keys))
    def release_buttons(self): self.releases += 1


class MockClipboardBackend:
    def __init__(self) -> None:
        self.text: str | None = None
        self.failures = 0

    def _maybe_fail(self):
        if self.failures > 0:
            self.failures -= 1
            raise RuntimeError("clipboard busy")
    def read_text(self): self._maybe_fail(); return self.text
    def write_text(self, text): self._maybe_fail(); self.text = text
    def clear(self): self._maybe_fail(); self.text = None


class MockRecycleBackend:
    def __init__(self) -> None:
        self.recycled: list[Path] = []
    def recycle(self, path: Path) -> None:
        self.recycled.append(path)


class MockBrowserBackend:
    def __init__(self) -> None:
        self.urls: list[str] = []
        self.accept = True
    def open(self, url): self.urls.append(url); return self.accept


class MockMediaBackend:
    def __init__(self) -> None: self.actions = []
    def perform(self, action, *, amount=1): self.actions.append((action, amount))


class MockPowerBackend:
    def __init__(self) -> None: self.actions = []; self.accept = True
    def perform(self, action): self.actions.append(action); return self.accept
