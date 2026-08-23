"""Process-wide desktop composition used by legacy tool functions."""

from __future__ import annotations

from .manager import DesktopManager


_manager: DesktopManager | None = None


def configure_desktop_manager(**kwargs) -> DesktopManager:
    global _manager
    _manager = DesktopManager(**kwargs)
    return _manager


def get_desktop_manager() -> DesktopManager:
    global _manager
    if _manager is None:
        from security.runtime import confirmation_manager

        _manager = DesktopManager(confirmation_manager=confirmation_manager)
    return _manager
