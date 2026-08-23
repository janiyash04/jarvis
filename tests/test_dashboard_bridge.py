import unittest

import dashboard_bridge


class FakeUI:
    def __init__(self):
        self.minimized = False
        self.shown = False
        self.dashboard_view = False

    def minimize_dashboard(self):
        self.minimized = True

    def is_minimized(self):
        return self.minimized

    def show(self):
        self.shown = True

    def show_dashboard_view(self):
        self.shown = True
        self.dashboard_view = True

    def cancel_auto_hide(self):
        pass


class DashboardBridgeTests(unittest.TestCase):
    def setUp(self):
        self.ui = FakeUI()
        dashboard_bridge.set_ui(self.ui)

    def tearDown(self):
        dashboard_bridge.set_ui(None)

    def test_minimize_and_dismiss_use_taskbar_minimize(self):
        dashboard_bridge.minimize_dashboard()
        self.assertTrue(self.ui.minimized)
        self.ui.minimized = False
        dashboard_bridge.dismiss_dashboard()
        self.assertTrue(self.ui.minimized)

    def test_bridge_reports_minimized_state(self):
        self.assertFalse(dashboard_bridge.is_minimized())
        dashboard_bridge.minimize_dashboard()
        self.assertTrue(dashboard_bridge.is_minimized())

    def test_show_is_explicit(self):
        dashboard_bridge.show_dashboard()
        self.assertTrue(self.ui.shown)
        self.assertTrue(self.ui.dashboard_view)


if __name__ == "__main__":
    unittest.main()
