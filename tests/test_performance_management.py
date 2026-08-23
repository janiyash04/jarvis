from pathlib import Path
import time
import unittest

from performance import (
    BenchmarkComparison,
    MetricName,
    PerformanceBudget,
    PerformanceSample,
    PerformanceTracker,
    ProcessResourceSampler,
    TTLCache,
)
from performance.runtime import performance_tracker
from providers import AIRequest, ProviderRegistry, ProviderRouter
from providers.mock import MockProvider
from security import ProviderPrivacyPolicy
from ui_system.panels import PanelDataProvider
from ui_system.settings import UISettingsStore


ROOT = Path(__file__).resolve().parent.parent


class PerformanceManagementTests(unittest.TestCase):
    def setUp(self):
        performance_tracker.clear()

    def tearDown(self):
        performance_tracker.clear()

    def test_sample_rejects_negative_values(self):
        with self.assertRaises(ValueError):
            PerformanceSample(MetricName.STARTUP, -1)

    def test_benchmark_comparison_reports_improvement(self):
        comparison = BenchmarkComparison("cache", 10, 2, 100)
        self.assertEqual(comparison.improvement_ms, 8)
        self.assertEqual(comparison.improvement_percent, 80)

    def test_budget_requires_matching_metric_unit_and_operation(self):
        budget = PerformanceBudget(MetricName.UI, 500, operation="dashboard_restore")
        self.assertTrue(budget.accepts(PerformanceSample(
            MetricName.UI, 499, tags={"operation": "dashboard_restore"}
        )))
        self.assertFalse(budget.accepts(PerformanceSample(
            MetricName.UI, 10, tags={"operation": "widget_open"}
        )))

    def test_tracker_history_is_bounded(self):
        tracker = PerformanceTracker(max_samples=2)
        tracker.record(MetricName.PLANNER, 1)
        tracker.record(MetricName.PLANNER, 2)
        tracker.record(MetricName.PLANNER, 3)
        self.assertEqual([sample.value for sample in tracker.samples()], [2, 3])

    def test_timer_records_success_and_tags(self):
        tracker = PerformanceTracker()
        with tracker.timer(MetricName.PROVIDER, tags={"provider": "mock"}):
            pass
        sample = tracker.samples()[0]
        self.assertEqual(sample.tags, {"provider": "mock", "outcome": "success"})

    def test_timer_records_failure_without_swallowing_it(self):
        tracker = PerformanceTracker()
        with self.assertRaises(RuntimeError):
            with tracker.timer(MetricName.CAMERA):
                raise RuntimeError("offline")
        self.assertEqual(tracker.samples()[0].tags["outcome"], "failed")

    def test_summary_is_deterministic(self):
        tracker = PerformanceTracker()
        for value in (4, 1, 3, 2):
            tracker.record(MetricName.STT, value)
        summary = tracker.summary(MetricName.STT)
        self.assertEqual(summary.count, 4)
        self.assertEqual(summary.minimum, 1)
        self.assertEqual(summary.median, 2.5)
        self.assertEqual(summary.maximum, 4)

    def test_tracker_can_be_cleared(self):
        tracker = PerformanceTracker()
        tracker.record(MetricName.RAM, 10, unit="bytes")
        tracker.clear()
        self.assertEqual(tracker.samples(), ())

    def test_ttl_cache_computes_once_before_expiry(self):
        calls = []
        cache = TTLCache(10)
        first = cache.get_or_compute("key", lambda: calls.append(1) or {"value": 1})
        second = cache.get_or_compute("key", lambda: calls.append(2) or {"value": 2})
        self.assertIs(first, second)
        self.assertEqual(calls, [1])

    def test_ttl_cache_expires_against_injected_clock(self):
        now = [0.0]
        cache = TTLCache(1, clock=lambda: now[0])
        cache.get_or_compute("key", lambda: 1)
        now[0] = 1.0
        self.assertEqual(cache.get_or_compute("key", lambda: 2), 2)

    def test_ttl_cache_evicts_oldest_entry(self):
        cache = TTLCache(10, max_entries=2)
        cache.get_or_compute("a", lambda: 1)
        cache.get_or_compute("b", lambda: 2)
        cache.get_or_compute("c", lambda: 3)
        self.assertIsNone(cache.get("a"))
        self.assertEqual(len(cache), 2)

    def test_ttl_cache_invalidation_is_exact_or_global(self):
        cache = TTLCache(10)
        cache.get_or_compute("a", lambda: 1)
        cache.get_or_compute("b", lambda: 2)
        cache.invalidate("a")
        self.assertIsNone(cache.get("a"))
        cache.invalidate()
        self.assertEqual(len(cache), 0)

    def test_resource_sampler_reports_cpu_ram_and_threads(self):
        wall = iter((0.0, 2.0))
        process = iter((0.0, 0.5))
        sampler = ProcessResourceSampler(
            wall_clock=lambda: next(wall), process_clock=lambda: next(process)
        )
        snapshot = sampler.snapshot()
        self.assertEqual(snapshot.cpu_percent, 25)
        self.assertGreater(snapshot.rss_bytes, 0)
        self.assertGreaterEqual(snapshot.thread_count, 1)

    def test_provider_router_records_provider_latency(self):
        registry = ProviderRegistry()
        registry.register(MockProvider("mock", ["done"]))
        response = ProviderRouter(registry, ProviderPrivacyPolicy()).generate(AIRequest("hello"))
        self.assertEqual(response.text, "done")
        sample = performance_tracker.samples(MetricName.PROVIDER)[0]
        self.assertEqual(sample.tags["provider"], "mock")

    def test_panel_cache_avoids_repeated_work_and_can_refresh(self):
        calls = []
        provider = PanelDataProvider(
            settings_store=UISettingsStore(ROOT / "does-not-exist-ui-settings.json"),
            plugin_provider=lambda: calls.append(1) or [{"id": "example"}],
        )
        self.assertEqual(provider.data_for("plugins"), [{"id": "example"}])
        self.assertEqual(provider.data_for("plugins"), [{"id": "example"}])
        self.assertEqual(calls, [1])
        provider.invalidate("plugins")
        provider.data_for("plugins")
        self.assertEqual(calls, [1, 1])

    def test_runtime_hot_paths_have_measurement_hooks(self):
        expected = {
            "main.py": "MetricName.PLANNER",
            "voice_manager.py": "MetricName.FIRST_AUDIO",
            "providers/router.py": "MetricName.PROVIDER",
            "vision/manager.py": "MetricName.CAPTURE",
            "ui.py": "operation=\"dashboard_restore\"",
        }
        for relative, marker in expected.items():
            self.assertIn(marker, (ROOT / relative).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
