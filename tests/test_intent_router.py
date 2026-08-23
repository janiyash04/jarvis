import unittest

from planner import IntentKind, RoutedIntent, route_intent


class IntentRouterTests(unittest.TestCase):
    def test_clear_control_intents_are_deterministic(self):
        cases = {
            "Stop": IntentKind.STOP,
            "go back to sleep": IntentKind.SLEEP,
            "quit jarvis": IntentKind.QUIT,
            "show the dashboard": IntentKind.DASHBOARD_SHOW,
            "hide the dashboard": IntentKind.DASHBOARD_MINIMIZE,
            "enter kiosk mode": IntentKind.KIOSK_ENTER,
            "show the taskbar": IntentKind.KIOSK_EXIT,
            "open the camera": IntentKind.CAMERA_OPEN,
            "turn off the camera": IntentKind.CAMERA_CLOSE,
            "start gesture control": IntentKind.GESTURE_START,
            "stop hand control": IntentKind.GESTURE_STOP,
            "volume up": IntentKind.MEDIA,
            "what time is it": IntentKind.DATETIME,
        }
        for transcript, expected in cases.items():
            with self.subTest(transcript=transcript):
                routed = route_intent(transcript)
                self.assertIsNotNone(routed)
                self.assertIs(routed.kind, expected)
                self.assertEqual(routed.original_transcript, transcript)
                self.assertGreaterEqual(routed.confidence, 0.9)

    def test_app_and_url_arguments_are_preserved(self):
        app = route_intent("open Notepad")
        self.assertIs(app.kind, IntentKind.APP_OPEN)
        self.assertEqual(app.arguments["app_name"], "notepad")
        url = route_intent("visit example.com/docs")
        self.assertIs(url.kind, IntentKind.URL_OPEN)
        self.assertEqual(url.arguments["url"], "https://example.com/docs")

    def test_widget_requests_are_not_misrouted_as_applications(self):
        cases = {
            "show me the diagnostics widget": "diagnostics",
            "open the memory widget jar": "memory",
            "open the mem": "memory",
            "open the plug": "plugins",
            "open the plugins switcher": "plugins",
            "show diagnosis widget": "diagnostics",
            "open the settings": "settings",
        }
        for transcript, widget in cases.items():
            with self.subTest(transcript=transcript):
                routed = route_intent(transcript)
                self.assertIs(routed.kind, IntentKind.WIDGET_OPEN)
                self.assertEqual(routed.arguments["widget"], widget)

        windows_settings = route_intent("open Windows Settings")
        self.assertIs(windows_settings.kind, IntentKind.APP_OPEN)

    def test_ambiguous_or_compound_commands_fall_back(self):
        for transcript in (
            "open it",
            "open the",
            "do something",
            "open the dashboard and camera",
            "open notepad then type hello",
        ):
            with self.subTest(transcript=transcript):
                self.assertIsNone(route_intent(transcript))

    def test_context_aware_correction(self):
        previous = RoutedIntent(IntentKind.DASHBOARD_SHOW, "show it", 0.95)
        corrected = route_intent("No, minimize it", previous=previous)
        self.assertIs(corrected.kind, IntentKind.DASHBOARD_MINIMIZE)
        self.assertEqual(corrected.original_transcript, "No, minimize it")

    def test_confidence_threshold_can_force_fallback(self):
        self.assertIsNone(route_intent("open notepad", confidence_threshold=0.99))


if __name__ == "__main__":
    unittest.main()
