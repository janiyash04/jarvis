"""Failure-isolated, timeout-bounded diagnostic service."""

from queue import Empty, Queue
from dataclasses import dataclass, replace
import threading
import time

from security import SecretRedactor

from .failure_detector import RepeatedFailureDetector
from .models import HealthCheckResult, HealthStatus, SelfCheckReport


@dataclass(frozen=True)
class HealthCheck:
    check_id: str
    title: str
    runner: object
    timeout_seconds: float = 2.0


def _redact_value(value, redactor: SecretRedactor):
    if isinstance(value, dict):
        output = {}
        for key, item in list(value.items())[:100]:
            lowered = str(key).lower()
            output[str(key)] = "[REDACTED]" if any(word in lowered for word in ("password", "token", "secret", "api_key")) else _redact_value(item, redactor)
        return output
    if isinstance(value, (list, tuple)):
        return [_redact_value(item, redactor) for item in list(value)[:100]]
    if isinstance(value, str):
        return redactor.redact(value[:4000]).text
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return redactor.redact(str(value)[:1000]).text


class DiagnosticService:
    def __init__(self, *, detector: RepeatedFailureDetector | None = None):
        self._checks: dict[str, HealthCheck] = {}
        self._lock = threading.RLock()
        self._redactor = SecretRedactor()
        self.detector = detector or RepeatedFailureDetector()
        self._last_report: SelfCheckReport | None = None

    def register(self, check: HealthCheck) -> None:
        if not callable(check.runner) or check.timeout_seconds <= 0:
            raise ValueError("health check must be callable with a positive timeout")
        with self._lock:
            if check.check_id in self._checks:
                raise ValueError(f"Health check already registered: {check.check_id}")
            self._checks[check.check_id] = check

    @property
    def last_report(self) -> SelfCheckReport | None:
        with self._lock:
            return self._last_report

    def run_check(self, check_id: str) -> HealthCheckResult:
        with self._lock:
            try:
                check = self._checks[check_id]
            except KeyError:
                raise KeyError(f"Unknown health check: {check_id}") from None
        started = time.perf_counter()
        completed: Queue = Queue(maxsize=1)

        def invoke() -> None:
            try:
                completed.put((True, check.runner()))
            except Exception as exc:
                completed.put((False, exc))

        worker = threading.Thread(target=invoke, name=f"health-{check_id}", daemon=True)
        worker.start()
        worker.join(check.timeout_seconds)
        if worker.is_alive():
            result = HealthCheckResult(
                check.check_id, check.title, HealthStatus.UNAVAILABLE,
                "Health check timed out.", "The subsystem did not answer in time.",
                ("Retry the self-check; inspect the local log if this repeats.",),
            )
        else:
            try:
                succeeded, value = completed.get_nowait()
            except Empty:
                succeeded, value = False, RuntimeError("check returned no result")
            if succeeded and isinstance(value, HealthCheckResult):
                result = value
            else:
                exc = value if isinstance(value, Exception) else TypeError("check did not return HealthCheckResult")
                result = HealthCheckResult(
                    check.check_id, check.title, HealthStatus.UNAVAILABLE,
                    "Health check failed safely.", f"{type(exc).__name__} while checking the subsystem.",
                    ("Inspect the local log for the full exception.",),
                )
        duration = (time.perf_counter() - started) * 1000
        sanitized = replace(
            result,
            check_id=check.check_id,
            title=check.title,
            summary=self._redactor.redact(result.summary).text,
            reason=self._redactor.redact(result.reason).text,
            remediation=tuple(self._redactor.redact(item).text for item in result.remediation),
            evidence=_redact_value(result.evidence, self._redactor),
            duration_ms=duration,
        )
        if sanitized.status is not HealthStatus.HEALTHY:
            self.detector.record(check_id, sanitized.status.value, sanitized.reason or sanitized.summary)
        return sanitized

    def run_all(self) -> SelfCheckReport:
        with self._lock:
            check_ids = tuple(self._checks)
        report = SelfCheckReport.from_checks(tuple(self.run_check(check_id) for check_id in check_ids))
        with self._lock:
            self._last_report = report
        return report

    @staticmethod
    def explain(report: SelfCheckReport) -> str:
        lines = [f"JARVIS self-check: {report.status.value}." ]
        for item in report.checks:
            line = f"{item.title}: {item.status.value} — {item.summary}"
            if item.reason:
                line += f" Reason: {item.reason}"
            if item.remediation and item.status is not HealthStatus.HEALTHY:
                line += f" Next: {item.remediation[0]}"
            lines.append(line)
        return "\n".join(lines)
