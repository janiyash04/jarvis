"""Provider-neutral structured results used by future tool migrations."""

from dataclasses import dataclass, field
from enum import Enum


class ResultStatus(str, Enum):
    SUCCESS = "success"
    FAILED = "failed"
    PARTIAL = "partial"
    UNKNOWN = "unknown"
    CANCELLED = "cancelled"
    SKIPPED = "skipped"


class VerificationStatus(str, Enum):
    VERIFIED = "verified"
    NOT_VERIFIED = "not_verified"
    INCONCLUSIVE = "inconclusive"
    NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True)
class VerificationResult:
    status: VerificationStatus
    verified: bool
    message: str = ""
    evidence: dict[str, object] = field(default_factory=dict)
    confidence: float = 1.0


@dataclass(frozen=True)
class Result:
    status: ResultStatus
    message: str
    data: dict[str, object] = field(default_factory=dict)
    error_code: str | None = None
    error_details: str | None = None
    verification: VerificationResult | None = None
    duration_ms: float | None = None

    @classmethod
    def success(
        cls,
        message: str,
        *,
        data: dict[str, object] | None = None,
        verification: VerificationResult | None = None,
        duration_ms: float | None = None,
    ) -> "Result":
        return cls(
            status=ResultStatus.SUCCESS,
            message=message,
            data=data or {},
            verification=verification,
            duration_ms=duration_ms,
        )

    @classmethod
    def failed(
        cls,
        message: str,
        *,
        error_code: str,
        error_details: str | None = None,
        data: dict[str, object] | None = None,
    ) -> "Result":
        return cls(
            status=ResultStatus.FAILED,
            message=message,
            data=data or {},
            error_code=error_code,
            error_details=error_details,
        )

