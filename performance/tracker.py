"""Thread-safe bounded performance tracing with negligible idle overhead."""

from collections import deque
from contextlib import contextmanager
import statistics
import threading
import time

from .models import MetricName, PerformanceSample, PerformanceSummary


class PerformanceTracker:
    def __init__(self, *, max_samples: int = 1000, clock=time.perf_counter):
        if max_samples <= 0:
            raise ValueError("max_samples must be positive")
        self._samples: deque[PerformanceSample] = deque(maxlen=max_samples)
        self._clock = clock
        self._lock = threading.RLock()

    def record(
        self,
        metric: MetricName | str,
        value: float,
        *,
        unit: str = "ms",
        tags: dict[str, str] | None = None,
    ) -> PerformanceSample:
        sample = PerformanceSample(MetricName(metric), float(value), unit, dict(tags or {}))
        with self._lock:
            self._samples.append(sample)
        return sample

    def record_duration(
        self,
        metric: MetricName | str,
        started: float,
        *,
        tags: dict[str, str] | None = None,
    ) -> PerformanceSample:
        return self.record(metric, (self._clock() - started) * 1000, tags=tags)

    @contextmanager
    def timer(self, metric: MetricName | str, *, tags: dict[str, str] | None = None):
        started = self._clock()
        outcome = "success"
        try:
            yield
        except Exception:
            outcome = "failed"
            raise
        finally:
            final_tags = dict(tags or {})
            final_tags.setdefault("outcome", outcome)
            self.record_duration(metric, started, tags=final_tags)

    def samples(self, metric: MetricName | str | None = None) -> tuple[PerformanceSample, ...]:
        with self._lock:
            values = tuple(self._samples)
        if metric is None:
            return values
        selected = MetricName(metric)
        return tuple(sample for sample in values if sample.metric is selected)

    def summary(self, metric: MetricName | str) -> PerformanceSummary | None:
        selected = self.samples(metric)
        if not selected:
            return None
        unit = selected[0].unit
        values = sorted(sample.value for sample in selected if sample.unit == unit)
        if not values:
            return None
        p95_index = min(len(values) - 1, max(0, int((len(values) - 1) * 0.95)))
        return PerformanceSummary(
            MetricName(metric), unit, len(values), values[0], statistics.median(values),
            values[p95_index], values[-1], statistics.mean(values),
        )

    def clear(self) -> None:
        with self._lock:
            self._samples.clear()
