"""Typed measurements for runtime latency and resource usage."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum


class MetricName(str, Enum):
    STARTUP = "startup"
    IMPORTS = "imports"
    IDLE_CPU = "idle_cpu"
    RAM = "ram"
    WAKE_WORD = "wake_word"
    STT = "stt"
    PLANNER = "planner"
    PROVIDER = "provider"
    FIRST_AUDIO = "first_audio"
    BARGE_IN = "barge_in"
    CAPTURE = "capture"
    CAMERA = "camera"
    UI = "ui"
    MEMORY = "memory"
    PLUGIN = "plugin"


@dataclass(frozen=True)
class PerformanceSample:
    metric: MetricName
    value: float
    unit: str = "ms"
    tags: dict[str, str] = field(default_factory=dict)
    recorded_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def __post_init__(self) -> None:
        if self.value < 0:
            raise ValueError("performance values cannot be negative")
        if not self.unit.strip():
            raise ValueError("unit is required")


@dataclass(frozen=True)
class PerformanceSummary:
    metric: MetricName
    unit: str
    count: int
    minimum: float
    median: float
    p95: float
    maximum: float
    mean: float


@dataclass(frozen=True)
class BenchmarkComparison:
    name: str
    before_ms: float
    after_ms: float
    iterations: int

    def __post_init__(self) -> None:
        if self.before_ms < 0 or self.after_ms < 0:
            raise ValueError("benchmark durations cannot be negative")
        if self.iterations <= 0:
            raise ValueError("iterations must be positive")

    @property
    def improvement_ms(self) -> float:
        return self.before_ms - self.after_ms

    @property
    def improvement_percent(self) -> float:
        if self.before_ms == 0:
            return 0.0
        return self.improvement_ms / self.before_ms * 100


@dataclass(frozen=True)
class ResourceSnapshot:
    cpu_percent: float
    rss_bytes: int
    thread_count: int
    captured_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


@dataclass(frozen=True)
class PerformanceBudget:
    metric: MetricName
    maximum: float
    unit: str = "ms"
    operation: str | None = None

    def accepts(self, sample: PerformanceSample) -> bool:
        if sample.metric is not self.metric or sample.unit != self.unit:
            return False
        if self.operation is not None and sample.tags.get("operation") != self.operation:
            return False
        return sample.value <= self.maximum
