from pathlib import Path
from tempfile import TemporaryDirectory
import os
import unittest

from core.result import ResultStatus, VerificationStatus
from tools import PermissionLevel, ToolMetadata, ToolRegistry
from verification import VerificationEngine, VerificationKind, VerificationRequest


class VerificationEngineTests(unittest.TestCase):
    def setUp(self):
        self.engine = VerificationEngine()

    def test_process_dashboard_camera_and_focus(self):
        process = self.engine.verify(
            VerificationRequest(VerificationKind.PROCESS, os.getpid())
        )
        self.assertTrue(process.verified)
        dashboard = self.engine.verify(
            VerificationRequest(VerificationKind.DASHBOARD, "minimized", "minimized")
        )
        self.assertTrue(dashboard.verified)
        camera = self.engine.verify(
            VerificationRequest(VerificationKind.CAMERA, True, False)
        )
        self.assertFalse(camera.verified)
        focus = self.engine.verify(
            VerificationRequest(VerificationKind.WINDOW_FOCUS, 123, 123)
        )
        self.assertTrue(focus.verified)

    def test_url_requires_observed_final_url(self):
        inconclusive = self.engine.verify(
            VerificationRequest(VerificationKind.URL, "https://example.com")
        )
        self.assertEqual(inconclusive.status, VerificationStatus.INCONCLUSIVE)
        verified = self.engine.verify(
            VerificationRequest(
                VerificationKind.URL,
                "https://EXAMPLE.com/",
                "https://example.com",
            )
        )
        self.assertTrue(verified.verified)

    def test_file_and_clipboard_read_back(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "value.txt"
            path.write_text("expected", encoding="utf-8")
            result = self.engine.verify(
                VerificationRequest(
                    VerificationKind.FILE,
                    "expected",
                    context={"path": str(path)},
                )
            )
            self.assertTrue(result.verified)
        clipboard = self.engine.verify(
            VerificationRequest(VerificationKind.CLIPBOARD, "a", "b")
        )
        self.assertFalse(clipboard.verified)

    def test_optional_visual_verification(self):
        skipped = self.engine.verify(
            VerificationRequest(VerificationKind.VISUAL, True)
        )
        self.assertEqual(skipped.status, VerificationStatus.NOT_APPLICABLE)
        passed = self.engine.verify(
            VerificationRequest(
                VerificationKind.VISUAL,
                True,
                0.95,
                {"threshold": 0.9},
            )
        )
        self.assertTrue(passed.verified)

    def test_tool_results_expose_execution_stage(self):
        registry = ToolRegistry()
        registry.register(
            ToolMetadata(
                "safe.test",
                "test",
                {"type": "object"},
                {"type": "object"},
                permission=PermissionLevel.SAFE,
            ),
            lambda: "done",
        )
        result = registry.execute("safe.test")
        self.assertEqual(result.status, ResultStatus.SUCCESS)
        self.assertEqual(result.as_dict()["stage"], "verified")


if __name__ == "__main__":
    unittest.main()
