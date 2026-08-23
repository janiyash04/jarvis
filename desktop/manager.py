"""Public composition root for deterministic desktop capabilities."""

from __future__ import annotations

from security.confirmations import ConfirmationManager

from .applications import ApplicationManager, ApplicationResolver
from .backends import (
    PyAutoGUIInputBackend,
    SystemBrowserBackend,
    WindowsApplicationBackend,
    WindowsClipboardBackend,
    WindowsMediaBackend,
    WindowsPowerBackend,
    WindowsRecycleBackend,
    WindowsWindowBackend,
)
from .browser import BrowserHandoff
from .clipboard import ClipboardManager
from .files import FileManager
from .input import InputController
from .media import MediaManager
from .power import PowerManager
from .windows import WindowManager


class DesktopManager:
    def __init__(
        self,
        *,
        resolver: ApplicationResolver | None = None,
        application_backend=None,
        window_backend=None,
        input_backend=None,
        clipboard_backend=None,
        recycle_backend=None,
        browser_backend=None,
        media_backend=None,
        power_backend=None,
        confirmation_manager: ConfirmationManager | None = None,
    ) -> None:
        confirmations = confirmation_manager or ConfirmationManager()
        self.windows = WindowManager(window_backend or WindowsWindowBackend())
        self.applications = ApplicationManager(
            resolver or ApplicationResolver(),
            application_backend or WindowsApplicationBackend(),
            self.windows,
        )
        self.input = InputController(input_backend or PyAutoGUIInputBackend(), self.windows)
        self.clipboard = ClipboardManager(clipboard_backend or WindowsClipboardBackend())
        self.files = FileManager(recycle_backend or WindowsRecycleBackend(), confirmations)
        self.browser = BrowserHandoff(browser_backend or SystemBrowserBackend())
        self.media = MediaManager(media_backend or WindowsMediaBackend())
        self.power = PowerManager(power_backend or WindowsPowerBackend(), confirmations)

    def stop_input(self) -> str:
        return self.input.cancel().message
