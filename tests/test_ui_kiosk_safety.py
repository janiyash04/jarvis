import unittest
from unittest.mock import Mock, call, patch

import pytest

from core import UIMode

# ui.py imports pywebview at module scope, which is Windows/desktop-only.
# Skip cleanly where it is unavailable instead of failing collection.
_ui = pytest.importorskip("ui", reason="pywebview not installed")
JarvisUI = _ui.JarvisUI


class KioskSafetyTests(unittest.TestCase):
    @staticmethod
    def bare_ui() -> JarvisUI:
        instance = JarvisUI.__new__(JarvisUI)
        instance._kiosk = False
        instance._pinned = False
        instance._user_minimized = True
        instance._stage_mode = "idle"
        instance._ready = Mock()
        instance._window = Mock()
        instance._call_js = Mock()
        instance.set_suspended = Mock()
        instance._cancel_hide = Mock()
        instance._record_ui_mode = Mock()
        instance._get_hwnd = Mock(return_value=123)
        instance.screen_x = 0
        instance.screen_y = 0
        instance.screen_w = 1920
        instance.screen_h = 1080
        instance.work_x = 0
        instance.work_y = 0
        instance.work_w = 1920
        instance.work_h = 1040
        return instance

    def test_enter_kiosk_restores_visible_dashboard_before_hiding_taskbar(self):
        ui = self.bare_ui()
        events = []
        ui._window.show.side_effect = lambda: events.append("show")
        ui._window.restore.side_effect = lambda: events.append("restore")
        with (
            patch("ui.win32_embed.set_topmost"),
            patch("ui.win32_embed.hide_taskbar", side_effect=lambda: events.append("hide_taskbar")),
        ):
            ui.enter_kiosk()

        self.assertLess(events.index("show"), events.index("hide_taskbar"))
        self.assertLess(events.index("restore"), events.index("hide_taskbar"))
        self.assertFalse(ui._user_minimized)
        self.assertEqual(ui._stage_mode, "dashboard")
        self.assertIn(call("jarvis.setLayout", "full"), ui._call_js.call_args_list)
        self.assertIn(call("jarvis.setMode", "dash"), ui._call_js.call_args_list)
        self.assertIn(call("jarvis.setKiosk", True), ui._call_js.call_args_list)
        ui._record_ui_mode.assert_called_once_with(UIMode.KIOSK, "kiosk_entered")

    def test_orb_transition_always_restores_taskbar_from_kiosk(self):
        ui = self.bare_ui()
        ui._kiosk = True
        ui._ui_settings = Mock(orb_corner="bottom-right", orb_size=300)
        ui._monitor = None
        ui._release_embedded_if_any = Mock()
        # 2026-11-07: pin_to_corner() now hands off to the companion orb layout
        # (set_layout("orb")) instead of the old "_pinned" ring widget, so the
        # window geometry is set_layout's job. What this test guards is unchanged:
        # leaving kiosk mode must always bring the taskbar back.
        ui.set_layout = Mock()
        with (
            patch("ui.win32_embed.show_taskbar") as show_taskbar,
            patch("ui.win32_embed.set_topmost"),
        ):
            ui.pin_to_corner()

        show_taskbar.assert_called_once_with()
        self.assertFalse(ui._kiosk)
        ui.set_layout.assert_called_once_with("orb")
        self.assertIn(call("jarvis.setKiosk", False), ui._call_js.call_args_list)


if __name__ == "__main__":
    unittest.main()
