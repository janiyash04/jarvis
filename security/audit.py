"""Hash-chained audit records with optional append-only JSONL persistence."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import threading

from tools.models import ToolMetadata, ToolResult

from .secrets import SecretRedactor


@dataclass(frozen=True)
class AuditRecord:
    sequence: int
    timestamp: str
    event: str
    tool: str
    owner: str
    permission: str
    target: str
    status: str
    verification: str | None
    error_code: str | None
    duration_ms: float
    previous_hash: str
    record_hash: str


class AuditLog:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path
        self._records: list[AuditRecord] = []
        self._lock = threading.RLock()
        self._redactor = SecretRedactor()

    def record_tool(
        self,
        metadata: ToolMetadata,
        arguments: dict[str, object],
        result: ToolResult,
    ) -> AuditRecord:
        target = self._redactor.redact(self._target(arguments)).text
        with self._lock:
            sequence = len(self._records) + 1
            previous_hash = self._records[-1].record_hash if self._records else "0" * 64
            payload = {
                "sequence": sequence,
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "event": "tool_execution",
                "tool": metadata.name,
                "owner": metadata.owner,
                "permission": metadata.permission.value,
                "target": target,
                "status": result.status.value,
                "verification": result.verification.status.value if result.verification else None,
                "error_code": result.error_code,
                "duration_ms": result.duration_ms,
                "previous_hash": previous_hash,
            }
            digest = hashlib.sha256(
                json.dumps(payload, sort_keys=True).encode("utf-8")
            ).hexdigest()
            record = AuditRecord(**payload, record_hash=digest)
            self._records.append(record)
            if self._path is not None:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                with self._path.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(asdict(record), sort_keys=True) + "\n")
            return record

    def records(self) -> tuple[AuditRecord, ...]:
        with self._lock:
            return tuple(self._records)

    def verify_integrity(self) -> bool:
        with self._lock:
            records = tuple(self._records)
        previous = "0" * 64
        for record in records:
            payload = asdict(record)
            digest = payload.pop("record_hash")
            if payload["previous_hash"] != previous:
                return False
            expected = hashlib.sha256(
                json.dumps(payload, sort_keys=True).encode("utf-8")
            ).hexdigest()
            if digest != expected:
                return False
            previous = digest
        return True

    @staticmethod
    def _target(arguments: dict[str, object]) -> str:
        for key in ("path", "recipient", "url", "app_name", "command", "target"):
            if key in arguments:
                return str(arguments[key])
        return "<none>"
