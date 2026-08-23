from pathlib import Path
import tempfile
import unittest

from core import StateManager, UIMode, VoiceState
from ui_system import (
    MonitorInfo,
    MonitorProvider,
    PanelDataProvider,
    UISettings,
    UISettingsStore,
    WidgetLifecycle,
    WidgetManager,
)
from ui_system.mocks import MockUIBackend
from ui_tools import coerce_ui_setting


ROOT = Path(__file__).resolve().parent.parent


class UIPolishTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.settings_path = Path(self.temp_dir.name) / "ui.json"
        self.store = UISettingsStore(self.settings_path)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_settings_have_safe_defaults_without_creating_a_file(self):
        self.assertEqual(self.store.load(), UISettings())
        self.assertFalse(self.settings_path.exists())

    def test_settings_persist_atomically(self):
        updated = self.store.update(reduced_motion=True, animation_intensity=0.4)
        self.assertTrue(updated.reduced_motion)
        self.assertEqual(self.store.load().animation_intensity, 0.4)
        self.assertFalse(self.settings_path.with_suffix(".tmp").exists())

    def test_settings_reject_unknown_and_out_of_range_values(self):
        with self.assertRaises(KeyError):
            self.store.update(secret="no")
        with self.assertRaises(ValueError):
            self.store.update(orb_size=100)
        with self.assertRaises(ValueError):
            self.store.update(animation_intensity=1.1)

    def test_corrupt_settings_fall_back_without_overwrite(self):
        self.settings_path.write_text("not json", encoding="utf-8")
        self.assertEqual(self.store.load(), UISettings())
        self.assertEqual(self.settings_path.read_text(encoding="utf-8"), "not json")

    @staticmethod
    def monitors():
        return (
            MonitorInfo("left", (-1920, 0, 1920, 1080), (-1920, 0, 1920, 1040)),
            MonitorInfo("primary", (0, 0, 2560, 1440), (0, 0, 2560, 1400), True),
        )

    def test_monitor_provider_selects_configured_display(self):
        provider = MonitorProvider(self.monitors)
        self.assertEqual(provider.select("left").monitor_id, "left")

    def test_disconnected_monitor_falls_back_to_primary(self):
        provider = MonitorProvider(self.monitors)
        self.assertEqual(provider.select("missing").monitor_id, "primary")

    def test_active_and_last_used_monitor_policies_are_explicit(self):
        provider = MonitorProvider(self.monitors)
        self.assertEqual(provider.select("active", active_monitor_id="left").monitor_id, "left")
        self.assertEqual(provider.select("last-used", last_monitor_id="left").monitor_id, "left")

    def test_orb_placement_supports_negative_coordinates(self):
        monitor = self.monitors()[0]
        self.assertEqual(monitor.place_orb("bottom-right", 300), (-316, 724))
        self.assertEqual(monitor.place_orb("top-left", 300), (-1904, 16))

    def test_widget_registry_rejects_unknown_types(self):
        with self.assertRaises(KeyError):
            WidgetManager().opening("made-up")

    def test_widget_lifecycle_is_observable(self):
        manager = WidgetManager()
        self.assertEqual(manager.opening("diagnostics").lifecycle, WidgetLifecycle.OPENING)
        opened = manager.opened("diagnostics", (10, 20, 560, 420))
        self.assertEqual(opened.lifecycle, WidgetLifecycle.OPEN)
        self.assertEqual(opened.bounds, (10, 20, 560, 420))
        self.assertEqual(manager.closed("diagnostics").lifecycle, WidgetLifecycle.CLOSED)

    def test_failed_widgets_are_not_considered_active(self):
        manager = WidgetManager()
        failed = manager.failed("memory", "offline")
        self.assertEqual(failed.metadata["error"], "offline")
        self.assertEqual(manager.active(), ())

    def test_panel_adapters_are_injectable_and_bounded_by_the_caller(self):
        panels = PanelDataProvider(
            settings_store=self.store,
            diagnostics_provider=lambda: {"cpu": 4},
            memory_provider=lambda: [{"id": "m1"}],
            plugin_provider=lambda: [{"id": "p1"}],
        )
        self.assertEqual(panels.data_for("diagnostics"), {"cpu": 4})
        self.assertEqual(panels.data_for("memory")[0]["id"], "m1")
        self.assertEqual(panels.data_for("plugins")[0]["id"], "p1")

    def test_diagnostics_panel_reads_typed_runtime_state(self):
        data = PanelDataProvider(
            state_manager=StateManager(), settings_store=self.store
        ).data_for("diagnostics")
        self.assertEqual(data["ui_mode"], UIMode.MINIMIZED.value)
        self.assertEqual(data["voice"], VoiceState.SLEEPING.value)

    def test_mock_backend_suspends_only_when_not_visible(self):
        backend = MockUIBackend()
        backend.show()
        self.assertFalse(backend.suspended)
        backend.pin_orb()
        self.assertFalse(backend.suspended)
        backend.minimize()
        self.assertTrue(backend.suspended)

    def test_setting_coercion_never_evaluates_expressions(self):
        self.assertIs(coerce_ui_setting("reduced motion", "on"), True)
        self.assertEqual(coerce_ui_setting("orb-size", "320"), 320)
        with self.assertRaises(ValueError):
            coerce_ui_setting("orb_size", "1 + 319")

    def test_shell_contains_pause_accessibility_and_system_panel_contracts(self):
        shell = (ROOT / "shell.html").read_text(encoding="utf-8")
        self.assertIn("setSuspended", shell)
        self.assertIn("visibilitychange", shell)
        self.assertIn("reduced-motion", shell)
        self.assertIn("setPanelData", shell)
        self.assertIn("['diagnostics','memory','plugins','settings']", shell)
        self.assertIn("if (S.suspended || document.hidden) return", shell)
        self.assertNotIn("setInterval(tickClock, 1000); tickClock();", shell)


if __name__ == "__main__":
    unittest.main()
