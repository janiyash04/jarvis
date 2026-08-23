"""Shared bounded performance services with lazy OS resource loading."""

import threading

from .tracker import PerformanceTracker


performance_tracker = PerformanceTracker(max_samples=2000)
_resource_sampler = None
_lock = threading.Lock()


def get_resource_sampler():
    global _resource_sampler
    if _resource_sampler is None:
        with _lock:
            if _resource_sampler is None:
                from .resources import ProcessResourceSampler

                _resource_sampler = ProcessResourceSampler()
    return _resource_sampler


def sample_resources(*, idle: bool = False):
    """Take one explicit sample; no polling thread consumes idle CPU."""
    from .models import MetricName

    snapshot = get_resource_sampler().snapshot()
    tags = {"state": "idle" if idle else "runtime"}
    performance_tracker.record(
        MetricName.IDLE_CPU, snapshot.cpu_percent, unit="percent", tags=tags
    )
    performance_tracker.record(
        MetricName.RAM, snapshot.rss_bytes, unit="bytes", tags=tags
    )
    return snapshot
