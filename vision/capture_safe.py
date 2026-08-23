"""Capture-safe dashboard exclusion with exact UI-state restoration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol
import time


@dataclass(frozen=True)
class CaptureUIState:
    attached: bool
    mode: str


class CaptureUI(Protocol):
    def snapshot(self) -> CaptureUIState: ...

    def exclude(self) -> bool: ...

    def restore(self, state: CaptureUIState) -> None: ...


class DashboardCaptureUI:
    """Late-bound adapter that keeps vision independent from the UI module."""

    def snapshot(self) -> CaptureUIState:
        import dashboard_bridge

        state = dashboard_bridge.capture_ui_state()
        return CaptureUIState(bool(state["attached"]), str(state["mode"]))

    def exclude(self) -> bool:
        import dashboard_bridge

        return dashboard_bridge.exclude_for_capture()

    def restore(self, state: CaptureUIState) -> None:
        import dashboard_bridge

        dashboard_bridge.restore_after_capture(
            {"attached": state.attached, "mode": state.mode}
        )


class CaptureSafeUIToken:
    """Temporarily excludes JARVIS and restores only the captured prior state."""

    _ALREADY_SAFE = frozenset({"unavailable", "hidden", "minimized"})

    def __init__(
        self,
        ui: CaptureUI,
        *,
        exclude_jarvis: bool = True,
        redraw_delay: float = 0.20,
    ) -> None:
        self._ui = ui
        self._exclude_jarvis = exclude_jarvis
        self._redraw_delay = max(0.0, redraw_delay)
        self.state: CaptureUIState | None = None
        self.dashboard_excluded = False
        self.changed_ui = False
        self.restored = False

    def __enter__(self) -> "CaptureSafeUIToken":
        self.state = self._ui.snapshot()
        if not self._exclude_jarvis:
            return self
        if not self.state.attached or self.state.mode in self._ALREADY_SAFE:
            self.dashboard_excluded = True
            return self
        self.dashboard_excluded = bool(self._ui.exclude())
        self.changed_ui = self.dashboard_excluded
        if self.changed_ui and self._redraw_delay:
            time.sleep(self._redraw_delay)
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        if self.changed_ui and self.state is not None:
            try:
                self._ui.restore(self.state)
                self.restored = True
            except Exception:
                # A restore failure must not hide the original capture failure.
                self.restored = False
        return False
