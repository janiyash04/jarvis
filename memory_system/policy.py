"""Storage policy for durable memory, including secret rejection."""

from dataclasses import dataclass

from security.secrets import SecretRedactor


class SecretMemoryRejected(ValueError):
    """Raised without echoing sensitive input when durable storage is unsafe."""


@dataclass(frozen=True)
class MemoryPolicyDecision:
    allowed: bool
    sanitized: str
    reason: str


class MemoryPolicy:
    """Reject secrets from durable memories and redact them from turn logs."""

    def __init__(self, redactor: SecretRedactor | None = None, *, max_chars: int = 20_000):
        self._redactor = redactor or SecretRedactor()
        self._max_chars = max_chars

    def inspect(self, value: object) -> MemoryPolicyDecision:
        text = str(value).strip()
        if not text:
            return MemoryPolicyDecision(False, "", "empty")
        if len(text) > self._max_chars:
            return MemoryPolicyDecision(False, "", "too_large")
        redacted = self._redactor.redact(text)
        if redacted.redaction_count:
            return MemoryPolicyDecision(False, redacted.text, "secret_detected")
        return MemoryPolicyDecision(True, text, "allowed")

    def require_safe(self, value: object) -> str:
        decision = self.inspect(value)
        if not decision.allowed:
            raise SecretMemoryRejected(
                "Memory was not stored because it was empty, oversized, or contained a secret."
            )
        return decision.sanitized

    def sanitize_conversation(self, value: object) -> str:
        """Conversation history remains useful while persisted secrets do not."""
        text = str(value).strip()
        if not text:
            return ""
        return self._redactor.redact(text[: self._max_chars]).text
