"""Freshness and target-consistency checks for delayed actions."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


@dataclass(frozen=True)
class ActionLease:
    request_id: str
    target_fingerprint: str
    issued_at: datetime
    max_age_seconds: float = 5.0


class StaleActionGuard:
    def __init__(self, *, now=None) -> None:
        self._now = now or (lambda: datetime.now(timezone.utc))

    def validate(
        self,
        lease: ActionLease,
        *,
        current_request_id: str,
        current_target_fingerprint: str,
    ) -> tuple[bool, str | None]:
        if lease.request_id != current_request_id:
            return False, "STALE_ACTION_BLOCKED"
        if lease.target_fingerprint != current_target_fingerprint:
            return False, "INVALID_TARGET"
        if self._now() > lease.issued_at + timedelta(seconds=lease.max_age_seconds):
            return False, "STALE_ACTION_BLOCKED"
        return True, None
