from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import pytest

# google_services imports the Google OAuth client stack at module scope.
# Where that optional dependency is absent (a non-Windows dev box, CI), skip
# this module cleanly rather than aborting collection for the whole suite.
google_services = pytest.importorskip(
    "google_services",
    reason="google-auth / google-api-python-client not installed",
)

import learning
import memory


class ConfirmationRegressionTests(unittest.TestCase):
    def test_denied_email_creates_no_gmail_draft(self):
        with (
            patch.object(google_services.voice, "confirm", return_value=False),
            patch.object(google_services, "build") as build,
        ):
            result = google_services.compose_email(
                "qa@example.com", "QA subject", "QA body"
            )

        build.assert_not_called()
        self.assertIn("didn't create a draft", result)

    def test_denied_exact_memory_delete_preserves_record(self):
        manager = Mock()
        manager.view.return_value = SimpleNamespace(title="QA memory")
        with (
            patch.object(memory, "get_manager", return_value=manager),
            patch.object(memory.voice, "confirm", return_value=False),
        ):
            result = memory.delete_memory("fact:qa")

        manager.delete.assert_not_called()
        self.assertIn("nothing was deleted", result)

    def test_denied_online_learning_never_touches_the_network(self):
        with (
            patch.object(learning.voice, "confirm", return_value=False),
            patch.object(learning.webtools, "_search_urls") as search,
        ):
            result = learning.learn_online("QA topic")

        search.assert_not_called()
        self.assertIn("didn't research or save", result)


if __name__ == "__main__":
    unittest.main()
