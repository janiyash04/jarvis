from pathlib import Path
from types import SimpleNamespace
import json
import sqlite3
import tempfile
import time
import unittest

from core import ResultStatus
from diagnostics import (
    DiagnosticExporter,
    DiagnosticService,
    HealthCheck,
    HealthCheckResult,
    HealthStatus,
    RepeatedFailureDetector,
    SelfCheckReport,
)
from diagnostics.checks import (
    camera_check,
    database_check,
    plugin_check,
    provider_check,
    tool_check,
    voice_check,
)
from providers import ProviderRegistry
from providers.mock import MockProvider


class UnhealthyProvider(MockProvider):
    def health(self):
        return False, "missing configuration"


class DiagnosticsSelfCheckTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

    def tearDown(self):
        self.temp_dir.cleanup()

    @staticmethod
    def result(check_id="test", status=HealthStatus.HEALTHY, **kwargs):
        return HealthCheckResult(check_id, "Test", status, kwargs.pop("summary", "ok"), **kwargs)

    def test_report_uses_worst_health_status(self):
        report = SelfCheckReport.from_checks((
            self.result("one"),
            self.result("two", HealthStatus.DEGRADED),
            self.result("three", HealthStatus.UNKNOWN),
        ))
        self.assertEqual(report.status, HealthStatus.DEGRADED)

    def test_duplicate_health_check_is_rejected(self):
        service = DiagnosticService()
        service.register(HealthCheck("one", "One", lambda: self.result()))
        with self.assertRaises(ValueError):
            service.register(HealthCheck("one", "One", lambda: self.result()))

    def test_check_exception_is_explained_without_secret_leak(self):
        service = DiagnosticService()

        def fail():
            raise RuntimeError("api_key=AIzaABCDEFGHIJKLMNOP")

        service.register(HealthCheck("provider", "Provider", fail))
        result = service.run_check("provider")
        self.assertEqual(result.status, HealthStatus.UNAVAILABLE)
        self.assertNotIn("AIza", json.dumps(result.as_dict()))
        self.assertIn("RuntimeError", result.reason)

    def test_timeout_returns_promptly_and_does_not_wait_for_worker(self):
        service = DiagnosticService()
        service.register(HealthCheck("slow", "Slow", lambda: time.sleep(0.2), timeout_seconds=0.01))
        started = time.perf_counter()
        result = service.run_check("slow")
        self.assertLess(time.perf_counter() - started, 0.1)
        self.assertEqual(result.status, HealthStatus.UNAVAILABLE)
        self.assertIn("timed out", result.summary.lower())

    def test_failure_detector_uses_bounded_threshold(self):
        detector = RepeatedFailureDetector(threshold=3, history_limit=3)
        detector.record("camera", "OFFLINE", "one")
        detector.record("camera", "OFFLINE", "two")
        self.assertEqual(detector.patterns(), ())
        detector.record("camera", "OFFLINE", "three")
        self.assertEqual(detector.patterns()[0].count, 3)

    def test_failure_detector_groups_tool_and_error_code(self):
        history = [
            SimpleNamespace(tool_name="camera.open", error_code="OFFLINE", status=ResultStatus.FAILED)
            for _ in range(3)
        ]
        patterns = RepeatedFailureDetector().analyze_tool_history(history)
        self.assertEqual((patterns[0].subsystem, patterns[0].error_code), ("camera.open", "OFFLINE"))

    def test_provider_check_explains_partial_availability(self):
        registry = ProviderRegistry()
        registry.register(MockProvider("local"))
        registry.register(UnhealthyProvider("cloud"))
        result = provider_check(registry)()
        self.assertEqual(result.status, HealthStatus.DEGRADED)
        self.assertIn("1 of 2", result.summary)
        self.assertIn("missing configuration", result.reason)

    def test_provider_check_explains_no_registered_provider(self):
        result = provider_check(ProviderRegistry())()
        self.assertEqual(result.status, HealthStatus.UNAVAILABLE)
        self.assertTrue(result.remediation)

    def test_voice_check_explains_unattached_runtime(self):
        result = voice_check(None)()
        self.assertEqual(result.status, HealthStatus.UNAVAILABLE)
        self.assertIn("not attached", result.summary)

    def test_voice_check_surfaces_last_audio_error(self):
        manager = SimpleNamespace(health=lambda: {
            "available": True, "worker_alive": True, "last_error": "microphone: device missing"
        })
        result = voice_check(manager)()
        self.assertEqual(result.status, HealthStatus.DEGRADED)
        self.assertIn("device missing", result.reason)

    def test_camera_check_does_not_probe_hardware(self):
        camera = SimpleNamespace(
            state=SimpleNamespace(value="closed"), last_error=None,
            active_consumers=lambda: frozenset(),
        )
        result = camera_check(SimpleNamespace(camera=camera))()
        self.assertEqual(result.status, HealthStatus.HEALTHY)
        self.assertFalse(result.evidence["device_probe_performed"])

    def test_camera_error_includes_actionable_reason(self):
        camera = SimpleNamespace(
            state=SimpleNamespace(value="error"), last_error="privacy denied",
            active_consumers=lambda: frozenset(),
        )
        result = camera_check(SimpleNamespace(camera=camera))()
        self.assertEqual(result.status, HealthStatus.UNAVAILABLE)
        self.assertIn("privacy denied", result.reason)
        self.assertTrue(result.remediation)

    def test_plugin_fault_degrades_only_plugin_check(self):
        record = SimpleNamespace(
            manifest=SimpleNamespace(plugin_id="example.bad"),
            health=SimpleNamespace(status=SimpleNamespace(value="unhealthy"), message="crashed"),
            state=SimpleNamespace(value="error"), last_error="crashed",
        )
        manager = SimpleNamespace(discover=lambda: (), list_plugins=lambda: (record,))
        result = plugin_check(manager)()
        self.assertEqual(result.status, HealthStatus.DEGRADED)
        self.assertIn("example.bad", result.reason)

    def test_database_check_is_read_only_and_reports_integrity(self):
        path = self.root / "memory.db"
        connection = sqlite3.connect(path)
        connection.execute("CREATE TABLE sample(id INTEGER PRIMARY KEY, value TEXT)")
        connection.execute("INSERT INTO sample(value) VALUES ('keep')")
        connection.commit()
        connection.close()
        before = path.read_bytes()
        result = database_check(path)()
        self.assertEqual(result.status, HealthStatus.HEALTHY)
        self.assertEqual(result.evidence["quick_check"], "ok")
        self.assertEqual(path.read_bytes(), before)

    def test_missing_database_has_specific_recovery_advice(self):
        result = database_check(self.root / "missing.db")()
        self.assertEqual(result.status, HealthStatus.UNAVAILABLE)
        self.assertIn("does not exist", result.summary)
        self.assertIn("backup", result.remediation[0].lower())

    def test_tool_check_reports_success_rate_and_repetition(self):
        history = tuple([
            SimpleNamespace(tool_name="camera.open", error_code="OFFLINE", status=ResultStatus.FAILED)
            for _ in range(3)
        ] + [
            SimpleNamespace(tool_name="time", error_code=None, status=ResultStatus.SUCCESS)
        ])
        registry = SimpleNamespace(history=lambda: history)
        result = tool_check(registry, RepeatedFailureDetector())()
        self.assertEqual(result.status, HealthStatus.DEGRADED)
        self.assertEqual(result.evidence["success_rate"], 0.25)
        self.assertIn("repeated 3 times", result.reason)

    def test_export_is_fixed_secret_free_and_unique(self):
        report = SelfCheckReport.from_checks((HealthCheckResult(
            "provider", "Provider", HealthStatus.UNAVAILABLE,
            "api_key=AIzaABCDEFGHIJKLMNOP", evidence={"token": "plain", "safe": "yes"},
        ),))
        exporter = DiagnosticExporter(self.root / "exports")
        first = exporter.export(report)
        second = exporter.export(report)
        self.assertNotEqual(first, second)
        self.assertEqual(first.parent, (self.root / "exports").resolve())
        payload = first.read_text(encoding="utf-8")
        self.assertNotIn("AIza", payload)
        self.assertNotIn("plain", payload)
        self.assertIn("[REDACTED]", payload)

    def test_self_check_explanation_names_reason_and_next_step(self):
        report = SelfCheckReport.from_checks((HealthCheckResult(
            "voice", "Voice", HealthStatus.UNAVAILABLE, "Voice worker stopped.",
            "Audio worker is closed.", ("Restart JARVIS.",),
        ),))
        text = DiagnosticService.explain(report)
        self.assertIn("Reason: Audio worker is closed.", text)
        self.assertIn("Next: Restart JARVIS.", text)


if __name__ == "__main__":
    unittest.main()
