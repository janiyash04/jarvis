"""Secret-redacted, fixed-directory diagnostic report export."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
from uuid import uuid4

from security import SecretRedactor

from .models import SelfCheckReport


class DiagnosticExporter:
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self._redactor = SecretRedactor()

    def _sanitize(self, value):
        if isinstance(value, dict):
            safe = {}
            for key, item in list(value.items())[:100]:
                lowered = str(key).lower()
                safe[str(key)] = "[REDACTED]" if any(term in lowered for term in ("password", "token", "secret", "api_key")) else self._sanitize(item)
            return safe
        if isinstance(value, list):
            return [self._sanitize(item) for item in value[:100]]
        if isinstance(value, str):
            return self._redactor.redact(value[:4000]).text
        if value is None or isinstance(value, (bool, int, float)):
            return value
        return self._redactor.redact(str(value)[:1000]).text

    def export(self, report: SelfCheckReport) -> Path:
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        self.root.mkdir(parents=True, exist_ok=True)
        destination = (
            self.root / f"jarvis-diagnostics-{timestamp}-{uuid4().hex[:8]}.json"
        ).resolve()
        if self.root not in destination.parents:
            raise ValueError("diagnostic export escaped its fixed directory")
        payload = self._sanitize(report.as_dict())
        temporary = destination.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(temporary, destination)
        return destination
