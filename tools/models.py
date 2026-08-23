"""Provider-neutral models used by the tool registry."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import threading

from core.result import ResultStatus, VerificationResult


class PermissionLevel(str, Enum):
    SAFE = "safe"
    SENSITIVE = "sensitive"
    DESTRUCTIVE = "destructive"
    EXTERNAL = "external"
    ADMINISTRATIVE = "administrative"


class VerificationStrategy(str, Enum):
    NOT_APPLICABLE = "not_applicable"
    RETURN_VALUE = "return_value"
    UI_STATE = "ui_state"
    CAMERA_STATE = "camera_state"
    PROCESS_STATE = "process_state"
    URL_STATE = "url_state"
    FILE_READ_BACK = "file_read_back"
    CLIPBOARD_READ_BACK = "clipboard_read_back"


class ExecutionStage(str, Enum):
    REQUESTED = "requested"
    STARTED = "started"
    VERIFIED = "verified"
    PARTIAL = "partial"
    FAILED = "failed"


class CancellationToken:
    """Thread-safe cooperative cancellation signal for one execution."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()


@dataclass(frozen=True)
class ToolMetadata:
    name: str
    description: str
    input_schema: dict[str, object]
    output_schema: dict[str, object]
    permission: PermissionLevel = PermissionLevel.SAFE
    destructive: bool = False
    requires_confirmation: bool = False
    timeout_seconds: float = 30.0
    verification_strategy: VerificationStrategy = VerificationStrategy.RETURN_VALUE
    owner: str = "core"
    cancellation_supported: bool = False

    def __post_init__(self) -> None:
        if not self.name or not self.name.strip():
            raise ValueError("Tool name cannot be empty")
        if self.timeout_seconds <= 0:
            raise ValueError("Tool timeout must be greater than zero")
        if self.destructive and self.permission is PermissionLevel.SAFE:
            raise ValueError("Destructive tools cannot use the SAFE permission level")


@dataclass(frozen=True)
class ToolResult:
    execution_id: str
    tool_name: str
    status: ResultStatus
    message: str
    data: dict[str, object] = field(default_factory=dict)
    error_code: str | None = None
    error_details: str | None = None
    verification: VerificationResult | None = None
    duration_ms: float = 0.0
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    completed_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    timed_out: bool = False
    cancellation_requested: bool = False
    permission: PermissionLevel = PermissionLevel.SAFE
    owner: str = "core"

    @property
    def stage(self) -> ExecutionStage:
        if self.status in {ResultStatus.FAILED, ResultStatus.CANCELLED, ResultStatus.SKIPPED}:
            return ExecutionStage.FAILED
        if self.status is ResultStatus.PARTIAL:
            return ExecutionStage.PARTIAL
        if self.verification is not None and self.verification.verified:
            return ExecutionStage.VERIFIED
        return ExecutionStage.STARTED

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
            "execution_id": self.execution_id,
            "tool_name": self.tool_name,
            "status": self.status.value,
            "stage": self.stage.value,
            "message": self.message,
            "data": self.data,
            "error_code": self.error_code,
            "error_details": self.error_details,
            "verification": verification,
            "duration_ms": self.duration_ms,
            "timed_out": self.timed_out,
            "cancellation_requested": self.cancellation_requested,
            "permission": self.permission.value,
            "owner": self.owner,
        }
