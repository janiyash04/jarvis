"""Measured latency, caching, and resource-management primitives.

The public symbols load on first access so importing one hot-path primitive
does not eagerly pull statistics and OS resource samplers into startup.
"""

from importlib import import_module

__all__ = [
    "BenchmarkComparison",
    "MetricName",
    "PerformanceBudget",
    "PerformanceSample",
    "PerformanceSummary",
    "PerformanceTracker",
    "ProcessResourceSampler",
    "ResourceSnapshot",
    "TTLCache",
]


_MODULE_BY_NAME = {
    "TTLCache": ".cache",
    "BenchmarkComparison": ".models",
    "MetricName": ".models",
    "PerformanceBudget": ".models",
    "PerformanceSample": ".models",
    "PerformanceSummary": ".models",
    "ResourceSnapshot": ".models",
    "ProcessResourceSampler": ".resources",
    "PerformanceTracker": ".tracker",
}


def __getattr__(name: str):
    module_name = _MODULE_BY_NAME.get(name)
    if module_name is None:
        raise AttributeError(name)
    value = getattr(import_module(module_name, __name__), name)
    globals()[name] = value
    return value
