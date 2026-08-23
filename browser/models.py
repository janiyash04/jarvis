"""Browser sessions, tabs, navigation, page, and download contracts."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from uuid import uuid4

from core import ResultStatus, VerificationResult


def new_browser_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


class BrowserLocation(str, Enum):
    EMBEDDED = "embedded_dashboard"
    EXTERNAL = "external_browser"
    AUTOMATION = "automation_browser"


class DownloadState(str, Enum):
    REQUESTED = "requested"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class BrowserTab:
    tab_id: str
    session_id: str
    requested_url: str
    current_url: str | None
    title: str | None
    location: BrowserLocation
    browser_name: str | None = None
    window_handle: int | None = None
    active: bool = True
    verified: bool = False
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class AdapterNavigation:
    requested_url: str
    final_url: str | None
    location: BrowserLocation
    browser_name: str | None
    tab_id: str | None
    window_handle: int | None
    title: str | None
    navigation_requested: bool
    verified: bool
    error_code: str | None = None
    message: str = ""
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class BrowserResult:
    status: ResultStatus
    message: str
    requested_url: str
    normalized_url: str | None = None
    final_url: str | None = None
    browser_name: str | None = None
    tab_id: str | None = None
    window_handle: int | None = None
    location: BrowserLocation | None = None
    navigation_requested: bool = False
    verification: VerificationResult | None = None
    error_code: str | None = None
    metadata: dict[str, object] = field(default_factory=dict)

    @property
    def verified(self) -> bool:
        return bool(self.verification and self.verification.verified)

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
            "status": self.status.value,
            "message": self.message,
            "requested_url": self.requested_url,
            "normalized_url": self.normalized_url,
            "final_url": self.final_url,
            "browser_name": self.browser_name,
            "tab_id": self.tab_id,
            "window_handle": self.window_handle,
            "location": self.location.value if self.location else None,
            "navigation_requested": self.navigation_requested,
            "verified": self.verified,
            "verification": verification,
            "error_code": self.error_code,
            "metadata": self.metadata,
        }


@dataclass(frozen=True)
class PageContent:
    requested_url: str
    final_url: str
    status_code: int
    title: str | None
    text: str
    content_type: str | None
    truncated: bool
    untrusted: bool = True


@dataclass(frozen=True)
class DownloadRecord:
    download_id: str
    url: str
    suggested_filename: str | None
    target_path: str | None
    state: DownloadState
    bytes_received: int = 0
    total_bytes: int | None = None
    error: str | None = None
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    completed_at: datetime | None = None
