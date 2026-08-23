"""Native-window discovery, focus, and exact active-window verification."""

from __future__ import annotations

from typing import Protocol
import time

from core import VerificationResult, VerificationStatus

from .models import WindowInfo


class WindowBackend(Protocol):
    def list_windows(self) -> list[WindowInfo]: ...

    def active_window(self) -> WindowInfo | None: ...

    def focus(self, handle: int) -> bool: ...


class WindowManager:
    def __init__(self, backend: WindowBackend, *, poll_interval: float = 0.05) -> None:
        self.backend = backend
        self.poll_interval = max(0.001, poll_interval)

    def list_windows(self) -> tuple[WindowInfo, ...]:
        return tuple(window for window in self.backend.list_windows() if window.visible)

    def get_active_window(self) -> WindowInfo | None:
        return self.backend.active_window()

    def find_for_process(self, process_id: int) -> WindowInfo | None:
        for window in self.list_windows():
            if window.process_id == process_id:
                return window
        return None

    def wait_for_process_window(self, process_id: int | None, *, timeout: float) -> WindowInfo | None:
        if process_id is None:
            return None
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            window = self.find_for_process(process_id)
            if window is not None:
                return window
            if time.monotonic() >= deadline:
                return None
            time.sleep(min(self.poll_interval, max(0.0, deadline - time.monotonic())))

    def focus_and_verify(self, handle: int, *, timeout: float = 1.0) -> VerificationResult:
        if handle <= 0:
            return VerificationResult(
                VerificationStatus.NOT_VERIFIED,
                False,
                "A valid target window handle is required.",
                {"target_handle": handle},
            )
        try:
            requested = self.backend.focus(handle)
        except Exception as exc:
            return VerificationResult(
                VerificationStatus.NOT_VERIFIED,
                False,
                f"Window focus failed: {exc}",
                {"target_handle": handle},
            )
        deadline = time.monotonic() + max(0.0, timeout)
        while requested:
            active = self.get_active_window()
            if active is not None and active.handle == handle:
                return VerificationResult(
                    VerificationStatus.VERIFIED,
                    True,
                    "The requested window is active.",
                    {"target_handle": handle, "active_handle": active.handle},
                )
            if time.monotonic() >= deadline:
                break
            time.sleep(min(self.poll_interval, max(0.0, deadline - time.monotonic())))
        active = self.get_active_window()
        return VerificationResult(
            VerificationStatus.NOT_VERIFIED,
            False,
            "Windows did not make the requested target active.",
            {
                "target_handle": handle,
                "active_handle": active.handle if active else None,
            },
        )

    def is_active(self, handle: int) -> bool:
        active = self.get_active_window()
        return bool(active is not None and active.handle == handle)
