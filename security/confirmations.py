"""Exact, expiring, single-use confirmation tokens."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import threading
from uuid import uuid4


def _canonical_hash(action: str, target: str, arguments: dict[str, object]) -> str:
    payload = json.dumps(
        {"action": action, "target": target, "arguments": arguments},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ConfirmationToken:
    token_id: str
    action: str
    target: str
    arguments_hash: str
    issued_at: datetime
    expires_at: datetime
    single_use: bool = True


@dataclass(frozen=True)
class ConfirmationDecision:
    allowed: bool
    error_code: str | None = None
    reason: str = ""


class ConfirmationManager:
    def __init__(self, *, now=None) -> None:
        self._now = now or (lambda: datetime.now(timezone.utc))
        self._issued: dict[str, ConfirmationToken] = {}
        self._used: set[str] = set()
        self._lock = threading.RLock()

    def issue(
        self,
        *,
        action: str,
        target: str,
        arguments: dict[str, object],
        ttl_seconds: float = 60,
    ) -> ConfirmationToken:
        if ttl_seconds <= 0 or ttl_seconds > 120:
            raise ValueError("Confirmation TTL must be between 0 and 120 seconds")
        issued_at = self._now()
        token = ConfirmationToken(
            token_id=f"confirm_{uuid4().hex}",
            action=action,
            target=target,
            arguments_hash=_canonical_hash(action, target, arguments),
            issued_at=issued_at,
            expires_at=issued_at + timedelta(seconds=ttl_seconds),
        )
        with self._lock:
            self._issued[token.token_id] = token
        return token

    def consume(
        self,
        token: object,
        *,
        action: str,
        target: str,
        arguments: dict[str, object],
    ) -> ConfirmationDecision:
        if not isinstance(token, ConfirmationToken):
            return ConfirmationDecision(False, "CONFIRMATION_REQUIRED", "Confirmation is required.")
        with self._lock:
            issued = self._issued.get(token.token_id)
            if issued != token:
                return ConfirmationDecision(False, "CONFIRMATION_SCOPE_MISMATCH", "Unknown confirmation token.")
            if token.token_id in self._used:
                return ConfirmationDecision(False, "CONFIRMATION_REPLAY", "Confirmation was already used.")
            if self._now() > token.expires_at:
                return ConfirmationDecision(False, "CONFIRMATION_EXPIRED", "Confirmation has expired.")
            expected = _canonical_hash(action, target, arguments)
            if expected != token.arguments_hash:
                return ConfirmationDecision(
                    False,
                    "CONFIRMATION_SCOPE_MISMATCH",
                    "Confirmation does not match the exact action and target.",
                )
            self._used.add(token.token_id)
        return ConfirmationDecision(True, reason="Exact confirmation accepted.")
