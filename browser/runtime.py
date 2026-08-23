"""Process-wide browser manager and production adapter selection."""

from __future__ import annotations

from .adapters import DashboardEmbedAdapter, SystemBrowserAdapter
from .manager import BrowserManager


_manager: BrowserManager | None = None


def configure_browser_manager(*, adapters=None, **kwargs) -> BrowserManager:
    global _manager
    if adapters is None:
        adapters = {
            "embedded": DashboardEmbedAdapter(),
            "external": SystemBrowserAdapter(),
        }
    _manager = BrowserManager(adapters, **kwargs)
    return _manager


def get_browser_manager() -> BrowserManager:
    global _manager
    if _manager is None:
        _manager = configure_browser_manager()
    return _manager
