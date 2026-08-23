"""Power operations with exact confirmation for restart and shutdown."""

from __future__ import annotations

from typing import Protocol

from security.confirmations import ConfirmationManager

from .models import DesktopResult, new_action_id


class PowerBackend(Protocol):
    def perform(self, action: str) -> bool: ...


class PowerManager:
    ACTIONS = frozenset({"lock", "sleep", "shutdown", "restart", "cancel"})
    CONFIRMED = frozenset({"shutdown", "restart"})

    def __init__(self, backend: PowerBackend, confirmations: ConfirmationManager) -> None:
        self.backend = backend
        self.confirmations = confirmations

    def execute(self, action: str, *, confirmation_token: object | None = None) -> DesktopResult:
        action_id = new_action_id()
        normalized = action.strip().lower()
        if normalized not in self.ACTIONS:
            return DesktopResult.failed(action_id, "Unknown power action.", error_code="INVALID_ARGUMENT")
        arguments = {"action": normalized}
        if normalized in self.CONFIRMED:
            decision = self.confirmations.consume(
                confirmation_token,
                action="power.execute",
                target=normalized,
                arguments=arguments,
            )
            if not decision.allowed:
                return DesktopResult.failed(
                    action_id,
                    f"{normalized.title()} requires exact confirmation.",
                    error_code=decision.error_code or "CONFIRMATION_REQUIRED",
                    error_details=decision.reason,
                )
        try:
            requested = bool(self.backend.perform(normalized))
        except Exception as exc:
            return DesktopResult.failed(action_id, "The power action failed.", error_code="POWER_ACTION_FAILED", error_details=str(exc))
        if not requested:
            return DesktopResult.failed(action_id, "Windows rejected the power action.", error_code="POWER_ACTION_FAILED")
        messages = {
            "lock": "Lock requested.",
            "sleep": "Sleep requested.",
            "shutdown": "Shutdown scheduled.",
            "restart": "Restart scheduled.",
            "cancel": "Pending shutdown or restart cancellation requested.",
        }
        return DesktopResult.success(action_id, messages[normalized], data={"action": normalized, "requested": True})
