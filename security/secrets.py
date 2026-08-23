"""Secret detection and deterministic redaction."""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class RedactionResult:
    text: str
    redaction_count: int


class SecretRedactor:
    _PATTERNS = (
        re.compile(r"(?i)\b(api[_ -]?key|token|password|secret)\b\s*[:=]\s*([^\s,;]+)"),
        re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}"),
        re.compile(r"\b(?:sk|AIza|ghp|github_pat_)[A-Za-z0-9_-]{12,}\b"),
        re.compile(r"\b(?:\d[ -]*?){13,19}\b"),
    )

    def redact(self, value: object) -> RedactionResult:
        text = str(value)
        count = 0
        for pattern in self._PATTERNS:
            text, replaced = pattern.subn("[REDACTED]", text)
            count += replaced
        return RedactionResult(text, count)
