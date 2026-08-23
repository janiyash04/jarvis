"""Deterministic and safety-verified Windows desktop engine."""

from .applications import ApplicationManager, ApplicationResolver
from .browser import BrowserHandoff
from .clipboard import ClipboardManager
from .files import FileManager
from .input import InputController
from .manager import DesktopManager
from .media import MediaManager
from .models import (
    ApplicationLaunchResult,
    ApplicationRecord,
    BrowserHandoffResult,
    ClipboardResult,
    DesktopAction,
    DesktopResult,
    DesktopSnapshot,
    FileInfo,
    WindowInfo,
)
from .power import PowerManager
from .windows import WindowManager

__all__ = [
    "ApplicationLaunchResult",
    "ApplicationManager",
    "ApplicationRecord",
    "ApplicationResolver",
    "BrowserHandoff",
    "BrowserHandoffResult",
    "ClipboardManager",
    "ClipboardResult",
    "DesktopAction",
    "DesktopManager",
    "DesktopResult",
    "DesktopSnapshot",
    "FileInfo",
    "FileManager",
    "InputController",
    "MediaManager",
    "PowerManager",
    "WindowInfo",
    "WindowManager",
]
