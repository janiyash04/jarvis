"""Deterministic media actions with configurable volume steps."""

from __future__ import annotations

from typing import Protocol

from .models import DesktopResult, new_action_id


class MediaBackend(Protocol):
    def perform(self, action: str, *, amount: int = 1) -> None: ...


class MediaManager:
    ACTIONS = frozenset({"play_pause", "next", "previous", "stop", "volume_up", "volume_down", "mute"})

    def __init__(self, backend: MediaBackend, *, default_volume_steps: int = 2) -> None:
        self.backend = backend
        self.default_volume_steps = max(1, default_volume_steps)

    def control(self, action: str, *, amount: int | None = None) -> DesktopResult:
        action_id = new_action_id()
        normalized = action.strip().lower().replace(" ", "_")
        if normalized not in self.ACTIONS:
            return DesktopResult.failed(action_id, f"Unknown media action '{action}'.", error_code="INVALID_ARGUMENT")
        steps = amount if amount is not None else (self.default_volume_steps if normalized.startswith("volume_") else 1)
        if steps <= 0 or steps > 20:
            return DesktopResult.failed(action_id, "Media step amount must be from 1 to 20.", error_code="INVALID_ARGUMENT")
        try:
            self.backend.perform(normalized, amount=steps)
            return DesktopResult.success(action_id, f"Media action requested: {normalized.replace('_', ' ')}.", data={"action": normalized, "amount": steps})
        except Exception as exc:
            return DesktopResult.failed(action_id, "Media control failed.", error_code="WINDOW_OPERATION_FAILED", error_details=str(exc))
