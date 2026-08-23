"""Bounded repeated-failure detection for checks and tool history."""

from collections import Counter, deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
import threading

from core import ResultStatus


@dataclass(frozen=True)
class FailureEvent:
    subsystem: str
    error_code: str
    message: str
    recorded_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True)
class FailurePattern:
    subsystem: str
    error_code: str
    count: int


class RepeatedFailureDetector:
    def __init__(self, *, threshold: int = 3, history_limit: int = 200):
        if threshold < 2 or history_limit <= 0:
            raise ValueError("invalid failure detector bounds")
        self.threshold = threshold
        self._events: deque[FailureEvent] = deque(maxlen=history_limit)
        self._lock = threading.RLock()

    def record(self, subsystem: str, error_code: str, message: str) -> None:
        with self._lock:
            self._events.append(FailureEvent(subsystem, error_code, message[:500]))

    def patterns(self) -> tuple[FailurePattern, ...]:
        with self._lock:
            counts = Counter((event.subsystem, event.error_code) for event in self._events)
        return tuple(
            FailurePattern(subsystem, code, count)
            for (subsystem, code), count in sorted(counts.items())
            if count >= self.threshold
        )

    def analyze_tool_history(self, history) -> tuple[FailurePattern, ...]:
        failures = Counter(
            (entry.tool_name, entry.error_code or entry.status.value)
            for entry in history
            if entry.status in {ResultStatus.FAILED, ResultStatus.CANCELLED}
        )
        return tuple(
            FailurePattern(name, code, count)
            for (name, code), count in sorted(failures.items())
            if count >= self.threshold
        )
