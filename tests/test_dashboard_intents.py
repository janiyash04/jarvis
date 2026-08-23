import unittest

from planner import DashboardIntent, detect_dashboard_intent


class DashboardIntentTests(unittest.TestCase):
    def test_explicit_show_phrases(self):
        for phrase in ("show the dashboard", "Can you bring up the dashboard again?"):
            with self.subTest(phrase=phrase):
                self.assertIs(detect_dashboard_intent(phrase), DashboardIntent.SHOW)

    def test_required_minimize_phrases(self):
        for phrase in (
            "turn off the dashboard for now",
            "hide the dashboard",
            "close the dashboard",
            "minimize the dashboard",
        ):
            with self.subTest(phrase=phrase):
                self.assertIs(detect_dashboard_intent(phrase), DashboardIntent.MINIMIZE)

    def test_voice_runtime_phrases_do_not_open_dashboard(self):
        for phrase in ("hey jarvis", "listen to me", "think about this", "say hello"):
            with self.subTest(phrase=phrase):
                self.assertIsNone(detect_dashboard_intent(phrase))


if __name__ == "__main__":
    unittest.main()
