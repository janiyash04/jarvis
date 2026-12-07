import tempfile
import threading
import time
import unittest
from pathlib import Path

from core import ResultStatus
from desktop import (
    ApplicationManager,
    ApplicationRecord,
    ApplicationResolver,
    BrowserHandoff,
    ClipboardManager,
    FileManager,
    InputController,
    MediaManager,
    PowerManager,
    WindowInfo,
    WindowManager,
)
from desktop.mocks import (
    MockApplicationBackend,
    MockBrowserBackend,
    MockClipboardBackend,
    MockInputBackend,
    MockMediaBackend,
    MockPowerBackend,
    MockWindowBackend,
)
from security.confirmations import ConfirmationManager


class ApplicationAndWindowTests(unittest.TestCase):
    def test_alias_resolution_is_deterministic_and_configurable(self):
        resolver = ApplicationResolver(
            records=(
                ApplicationRecord(
                    "editor",
                    "Editor",
                    ("editor", "edit"),
                    launch_command=("editor.exe",),
                ),
            ),
            aliases={"my tool": ("C:\\Tools\\mine.exe", "--safe")},
        )
        self.assertEqual(resolver.resolve("EDIT").app_id, "editor")
        configured = resolver.resolve("my-tool")
        self.assertEqual(configured.launch_command, ("C:\\Tools\\mine.exe", "--safe"))
        self.assertIsNone(resolver.resolve("unknown application"))

    def test_application_launch_distinguishes_visible_window_from_process(self):
        windows_backend = MockWindowBackend()
        windows = WindowManager(windows_backend, poll_interval=0.001)
        app_backend = MockApplicationBackend(windows_backend)
        resolver = ApplicationResolver(
            records=(ApplicationRecord("editor", "Editor", ("editor",), launch_command=("editor.exe",)),)
        )
        apps = ApplicationManager(resolver, app_backend, windows)

        verified = apps.open("editor", timeout=0)
        self.assertEqual(verified.status, ResultStatus.SUCCESS)
        self.assertTrue(verified.data["window_visible"])

        app_backend.create_window = False
        partial = apps.open("editor", timeout=0)
        self.assertEqual(partial.status, ResultStatus.PARTIAL)
        self.assertTrue(partial.data["process_started"])
        self.assertFalse(partial.data["window_detected"])

    def test_window_focus_reports_exact_active_handle(self):
        backend = MockWindowBackend()
        backend.add(WindowInfo(10, 100, "Editor"))
        backend.add(WindowInfo(20, 200, "Other", active=True))
        windows = WindowManager(backend, poll_interval=0.001)
        self.assertTrue(windows.focus_and_verify(10, timeout=0).verified)
        backend.focus_allowed = False
        self.assertFalse(windows.focus_and_verify(20, timeout=0).verified)


class SafeInputTests(unittest.TestCase):
    def setUp(self):
        self.windows_backend = MockWindowBackend()
        self.windows_backend.add(WindowInfo(10, 100, "Target", active=True))
        self.windows_backend.add(WindowInfo(20, 200, "Wrong"))
        self.windows = WindowManager(self.windows_backend, poll_interval=0.001)
        self.backend = MockInputBackend()
        self.input = InputController(self.backend, self.windows)

    def test_typing_without_target_never_emits_text(self):
        result = self.input.safe_type("secret", target_window=0, interval=0)
        self.assertEqual(result.error_code, "INPUT_TARGET_NOT_VERIFIED")
        self.assertEqual(self.backend.typed, "")

    def test_typing_focus_failure_never_emits_text(self):
        self.windows_backend.focus_allowed = False
        self.windows_backend.active_handle = 20
        result = self.input.safe_type("hello", target_window=10, interval=0)
        self.assertEqual(result.error_code, "INPUT_TARGET_NOT_VERIFIED")
        self.assertEqual(self.backend.typed, "")

    def test_typing_stops_as_soon_as_active_window_changes(self):
        def steal_focus(_character):
            self.windows_backend.active_handle = 20

        self.backend.on_write = steal_focus
        result = self.input.safe_type("hello", target_window=10, interval=0)
        self.assertEqual(result.error_code, "INPUT_TARGET_NOT_VERIFIED")
        self.assertEqual(self.backend.typed, "h")

    def test_verified_target_receives_complete_text(self):
        result = self.input.safe_type("hello", target_window=10, interval=0)
        self.assertEqual(result.status, ResultStatus.SUCCESS)
        self.assertEqual(self.backend.typed, "hello")
        self.assertTrue(result.verification.verified)

    def test_mouse_bounds_are_enforced(self):
        result = self.input.move_mouse(5000, 20, duration=0)
        self.assertEqual(result.status, ResultStatus.FAILED)
        self.assertEqual(self.backend.moves, [])

    def test_active_mouse_movement_is_cooperatively_cancelled(self):
        results = []
        worker = threading.Thread(
            target=lambda: results.append(self.input.move_mouse(1000, 500, duration=0.3))
        )
        worker.start()
        deadline = time.time() + 1
        while len(self.backend.moves) < 2 and time.time() < deadline:
            time.sleep(0.002)
        self.input.cancel()
        worker.join(timeout=1)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results[0].status, ResultStatus.CANCELLED)
        self.assertGreaterEqual(self.backend.releases, 1)


class ClipboardAndFileTests(unittest.TestCase):
    def test_clipboard_retries_and_verifies_read_back(self):
        backend = MockClipboardBackend()
        backend.failures = 1
        manager = ClipboardManager(backend, retries=3, retry_delay=0)
        result = manager.write("hello")
        self.assertEqual(result.status, ResultStatus.SUCCESS)
        self.assertTrue(result.verification.verified)
        self.assertEqual(manager.read().data["text"], "hello")

    def test_atomic_write_replaces_and_reads_back_exact_content(self):
        confirmations = ConfirmationManager()
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "config.json"
            target.write_text("old", encoding="utf-8")
            manager = FileManager(_NoopRecycle(), confirmations)
            result = manager.atomic_write(str(target), '{"safe": true}')
            self.assertEqual(result.status, ResultStatus.SUCCESS)
            self.assertTrue(result.data["atomic_replace"])
            self.assertEqual(target.read_text(encoding="utf-8"), '{"safe": true}')
            self.assertEqual(list(Path(folder).glob("*.tmp")), [])

    def test_delete_requires_exact_single_use_confirmation(self):
        confirmations = ConfirmationManager()
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "remove.txt"
            target.write_text("data", encoding="utf-8")
            recycle = _RemovingRecycle()
            manager = FileManager(recycle, confirmations)
            arguments = {"path": str(target.resolve()), "permanent": False}
            wrong = confirmations.issue(
                action="file.delete",
                target=str(target.resolve()) + ".other",
                arguments=arguments,
            )
            denied = manager.delete(str(target), confirmation_token=wrong)
            self.assertEqual(denied.status, ResultStatus.FAILED)
            self.assertTrue(target.exists())

            token = confirmations.issue(
                action="file.delete",
                target=str(target.resolve()),
                arguments=arguments,
            )
            deleted = manager.delete(str(target), confirmation_token=token)
            self.assertEqual(deleted.status, ResultStatus.SUCCESS)
            self.assertTrue(deleted.data["recoverable"])
            self.assertFalse(target.exists())
            replay = manager.delete(str(target), confirmation_token=token)
            self.assertEqual(replay.error_code, "CONFIRMATION_REPLAY")


class _NoopRecycle:
    def recycle(self, path):
        pass


class _RemovingRecycle:
    def __init__(self):
        self.targets = []

    def recycle(self, path):
        self.targets.append(path)
        path.unlink()


class BrowserMediaPowerTests(unittest.TestCase):
    def test_browser_handoff_normalizes_but_does_not_claim_navigation(self):
        backend = MockBrowserBackend()
        result = BrowserHandoff(backend).open("example.com/docs")
        self.assertEqual(result.status, ResultStatus.PARTIAL)
        self.assertEqual(backend.urls, ["https://example.com/docs"])
        self.assertFalse(result.data["verified"])
        rejected = BrowserHandoff(backend).open("file:///secret.txt")
        self.assertEqual(rejected.status, ResultStatus.FAILED)

    def test_media_uses_configurable_volume_steps(self):
        backend = MockMediaBackend()
        media = MediaManager(backend, default_volume_steps=3)
        self.assertEqual(media.control("volume up").status, ResultStatus.SUCCESS)
        self.assertEqual(backend.actions, [("volume_up", 3)])

    def test_power_restart_and_shutdown_require_exact_confirmation(self):
        confirmations = ConfirmationManager()
        backend = MockPowerBackend()
        power = PowerManager(backend, confirmations)
        denied = power.execute("shutdown")
        self.assertEqual(denied.error_code, "CONFIRMATION_REQUIRED")
        self.assertEqual(backend.actions, [])

        arguments = {"action": "shutdown"}
        token = confirmations.issue(
            action="power.execute",
            target="shutdown",
            arguments=arguments,
        )
        accepted = power.execute("shutdown", confirmation_token=token)
        self.assertEqual(accepted.status, ResultStatus.SUCCESS)
        self.assertEqual(backend.actions, ["shutdown"])
        mismatched = power.execute("restart", confirmation_token=token)
        self.assertNotEqual(mismatched.status, ResultStatus.SUCCESS)


if __name__ == "__main__":
    unittest.main()


class StoreAppStubTests(unittest.TestCase):
    """2026-10-11: Windows 11 notepad.exe/calc.exe hand off to another process."""

    def test_window_from_a_different_process_is_verified_by_title(self):
        from desktop.applications import ApplicationManager, ApplicationResolver
        from desktop.mocks import MockWindowBackend
        from desktop.models import ApplicationRecord, WindowInfo
        from desktop.windows import WindowManager

        backend = MockWindowBackend()
        backend.add(WindowInfo(1, 50, "Inbox - Gmail - Google Chrome"))

        class StubLauncher:
            def launch(self, record):
                backend.add(WindowInfo(77, 9999, "Untitled - Notepad"))  # owned by another pid
                return 4242

        resolver = ApplicationResolver(records=(ApplicationRecord("notepad", "Notepad", ("notepad",), launch_command=("notepad.exe",)),))
        apps = ApplicationManager(resolver, StubLauncher(), WindowManager(backend, poll_interval=0.001))
        result = apps.open("notepad", timeout=0.5)
        self.assertEqual(result.status, ResultStatus.SUCCESS)
        self.assertEqual(result.data["window_handle"], 77)

    def test_unrelated_new_window_is_not_mistaken_for_the_app(self):
        from desktop.applications import ApplicationManager, ApplicationResolver
        from desktop.mocks import MockWindowBackend
        from desktop.models import ApplicationRecord, WindowInfo
        from desktop.windows import WindowManager

        backend = MockWindowBackend()

        class StubLauncher:
            def launch(self, record):
                backend.add(WindowInfo(88, 1, "Downloads"))
                return 4243

        resolver = ApplicationResolver(records=(ApplicationRecord("calc", "Calculator", ("calc",), launch_command=("calc.exe",)),))
        apps = ApplicationManager(resolver, StubLauncher(), WindowManager(backend, poll_interval=0.001))
        self.assertEqual(apps.open("calc", timeout=0.2).status, ResultStatus.PARTIAL)


class SettingsResolutionTests(unittest.TestCase):
    def test_settings_and_ms_settings_uris_resolve(self):
        from desktop.applications import ApplicationResolver
        resolver = ApplicationResolver()
        for name in ("Settings", "windows settings", "ms-settings:about"):
            record = resolver.resolve(name)
            self.assertIsNotNone(record, name)
            self.assertTrue(record.metadata.get("path_target"))
            self.assertTrue(record.launch_command[0].startswith("ms-settings:"))
