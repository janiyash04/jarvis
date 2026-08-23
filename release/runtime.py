"""Lazy crash-recovery service for the installed application."""

from pathlib import Path

from .crash_recovery import CrashRecoveryManager


_ROOT = Path(__file__).resolve().parent.parent
crash_recovery = CrashRecoveryManager(_ROOT / ".release/crash-state.json")
