"""Typed contracts for deterministic Windows desktop actions."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from core import ResultStatus, VerificationResult
from tools import PermissionLevel, VerificationStrategy


def new_action_id() -> str:
    return f"desktop_{uuid4().hex}"


@dataclass(frozen=True)
class DesktopAction:
    action_id: str
    action_type: str
    arguments: dict[str, object]
    permission_level: PermissionLevel = PermissionLevel.SAFE
    timeout_seconds: float = 10.0
    confirmation_token: object | None = field(default=None, repr=False, compare=False)
    verification_strategy: VerificationStrategy = VerificationStrategy.RETURN_VALUE
    cancellable: bool = True
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class DesktopResult:
    action_id: str
    status: ResultStatus
    message: str
    data: dict[str, object] = field(default_factory=dict)
    verification: VerificationResult | None = None
    error_code: str | None = None
    error_details: str | None = None
    duration_ms: float = 0.0

    @classmethod
    def success(
        cls,
        action_id: str,
        message: str,
        *,
        data: dict[str, object] | None = None,
        verification: VerificationResult | None = None,
        duration_ms: float = 0.0,
    ) -> "DesktopResult":
        return cls(
            action_id,
            ResultStatus.SUCCESS,
            message,
            data or {},
            verification,
            duration_ms=duration_ms,
        )

    @classmethod
    def partial(
        cls,
        action_id: str,
        message: str,
        *,
        data: dict[str, object] | None = None,
        verification: VerificationResult | None = None,
        error_code: str | None = None,
        duration_ms: float = 0.0,
    ) -> "DesktopResult":
        return cls(
            action_id,
            ResultStatus.PARTIAL,
            message,
            data or {},
            verification,
            error_code=error_code,
            duration_ms=duration_ms,
        )

    @classmethod
    def failed(
        cls,
        action_id: str,
        message: str,
        *,
        error_code: str,
        error_details: str | None = None,
        data: dict[str, object] | None = None,
        duration_ms: float = 0.0,
    ) -> "DesktopResult":
        return cls(
            action_id,
            ResultStatus.FAILED,
            message,
            data or {},
            error_code=error_code,
            error_details=error_details,
            duration_ms=duration_ms,
        )

    @classmethod
    def cancelled(cls, action_id: str, message: str) -> "DesktopResult":
        return cls(
            action_id,
            ResultStatus.CANCELLED,
            message,
            error_code="INPUT_CANCELLED",
        )

    def as_dict(self) -> dict[str, object]:
        verification = None
        if self.verification is not None:
            verification = {
                "status": self.verification.status.value,
                "verified": self.verification.verified,
                "message": self.verification.message,
                "evidence": self.verification.evidence,
                "confidence": self.verification.confidence,
            }
        return {
            "action_id": self.action_id,
            "status": self.status.value,
            "message": self.message,
            "data": self.data,
            "verification": verification,
            "error_code": self.error_code,
            "error_details": self.error_details,
            "duration_ms": self.duration_ms,
        }


@dataclass(frozen=True)
class ApplicationRecord:
    app_id: str
    display_name: str
    aliases: tuple[str, ...]
    executable_path: str | None = None
    launch_command: tuple[str, ...] | None = None
    package_id: str | None = None
    preferred: bool = False
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class ApplicationLaunchResult:
    requested_name: str
    resolved_name: str | None
    executable_path: str | None
    process_id: int | None
    window_handle: int | None
    window_title: str | None
    process_started: bool
    window_detected: bool
    window_visible: bool


@dataclass(frozen=True)
class WindowInfo:
    handle: int
    process_id: int
    title: str
    class_name: str = ""
    bounds: tuple[int, int, int, int] = (0, 0, 0, 0)
    visible: bool = True
    minimized: bool = False
    maximized: bool = False
    active: bool = False
    monitor_id: str | None = None
    topmost: bool = False


@dataclass(frozen=True)
class ClipboardResult:
    format: str | None
    text: str | None
    empty: bool


@dataclass(frozen=True)
class FileInfo:
    path: str
    name: str
    extension: str
    is_file: bool
    is_directory: bool
    size_bytes: int | None
    modified_at: datetime | None
    created_at: datetime | None
    exists: bool


@dataclass(frozen=True)
class BrowserHandoffResult:
    requested_url: str
    normalized_url: str
    browser_name: str | None
    process_id: int | None
    window_handle: int | None
    navigation_requested: bool
    final_url: str | None
    verified: bool


@dataclass(frozen=True)
class DesktopSnapshot:
    active_window: WindowInfo | None
    visible_windows: tuple[WindowInfo, ...]
    running_apps: tuple[str, ...]
    cursor_position: tuple[int, int]
    clipboard_format: str | None
    timestamp: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
