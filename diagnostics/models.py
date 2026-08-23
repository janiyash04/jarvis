"""Typed health-check and self-check report contracts."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum


class HealthStatus(str, Enum):
    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


_SEVERITY = {
    HealthStatus.HEALTHY: 0,
    HealthStatus.UNKNOWN: 1,
    HealthStatus.DEGRADED: 2,
    HealthStatus.UNAVAILABLE: 3,
}


@dataclass(frozen=True)
class HealthCheckResult:
    check_id: str
    title: str
    status: HealthStatus
    summary: str
    reason: str = ""
    remediation: tuple[str, ...] = ()
    evidence: dict[str, object] = field(default_factory=dict)
    duration_ms: float = 0.0

    def __post_init__(self) -> None:
        if not self.check_id.strip() or not self.title.strip():
            raise ValueError("check_id and title are required")
        if self.duration_ms < 0:
            raise ValueError("duration_ms cannot be negative")

    def as_dict(self) -> dict[str, object]:
        return {
            "id": self.check_id,
            "title": self.title,
            "status": self.status.value,
            "summary": self.summary,
            "reason": self.reason,
            "remediation": list(self.remediation),
            "evidence": self.evidence,
            "duration_ms": round(self.duration_ms, 3),
        }


@dataclass(frozen=True)
class SelfCheckReport:
    status: HealthStatus
    checks: tuple[HealthCheckResult, ...]
    generated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @classmethod
    def from_checks(cls, checks: tuple[HealthCheckResult, ...]) -> "SelfCheckReport":
        status = max((item.status for item in checks), key=lambda item: _SEVERITY[item], default=HealthStatus.UNKNOWN)
        return cls(status, checks)

    def as_dict(self) -> dict[str, object]:
        return {
            "status": self.status.value,
            "generated_at": self.generated_at.isoformat(),
            "checks": [item.as_dict() for item in self.checks],
        }
