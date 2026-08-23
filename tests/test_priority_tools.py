import unittest
from types import SimpleNamespace
from unittest.mock import patch

from core.result import ResultStatus
from tools.models import PermissionLevel, VerificationStrategy
from tools.priority import priority_registry


class PriorityToolTests(unittest.TestCase):
    def test_all_roadmap_priority_tools_are_registered(self):
        expected = {
            "dashboard.show", "dashboard.minimize", "camera.open", "camera.close",
            "app.open", "url.open", "file.read", "file.write",
            "clipboard.read", "clipboard.write", "media.control", "datetime.current",
        }
        self.assertEqual({item.name for item in priority_registry.list_tools()}, expected)

    def test_destructive_file_write_declares_confirmation_and_read_back(self):
        item = priority_registry.metadata("file.write")
        self.assertEqual(item.permission, PermissionLevel.DESTRUCTIVE)
        self.assertTrue(item.destructive)
        self.assertTrue(item.requires_confirmation)
        self.assertEqual(item.verification_strategy, VerificationStrategy.FILE_READ_BACK)

    def test_minimize_adapter_returns_structured_verified_result(self):
        fake_actions = SimpleNamespace(
            dismiss_dashboard=lambda: "Dashboard minimized."
        )
        with patch.dict("sys.modules", {"actions": fake_actions}), patch(
            "dashboard_bridge.is_available", return_value=True
        ), patch(
            "dashboard_bridge.is_minimized", return_value=True
        ):
            result = priority_registry.execute("dashboard.minimize")
        self.assertEqual(result.status, ResultStatus.SUCCESS)
        self.assertTrue(result.verification.verified)
        self.assertEqual(result.tool_name, "dashboard.minimize")


if __name__ == "__main__":
    unittest.main()
