"""State-aware browser selection, navigation, tabs, pages, and downloads."""

from .adapters import (
    AutomationBrowserAdapter,
    DashboardEmbedAdapter,
    SystemBrowserAdapter,
)
from .downloads import DownloadTracker
from .manager import BrowserManager, canonical_url
from .models import (
    AdapterNavigation,
    BrowserLocation,
    BrowserResult,
    BrowserTab,
    DownloadRecord,
    DownloadState,
    PageContent,
)
from .page_reader import PageReader, readable_text
from .policy import BrowserSelector, EmbedPolicy
from .tabs import TabRegistry

__all__ = [
    "AdapterNavigation",
    "AutomationBrowserAdapter",
    "BrowserLocation",
    "BrowserManager",
    "BrowserResult",
    "BrowserSelector",
    "BrowserTab",
    "DashboardEmbedAdapter",
    "DownloadRecord",
    "DownloadState",
    "DownloadTracker",
    "EmbedPolicy",
    "PageContent",
    "PageReader",
    "SystemBrowserAdapter",
    "TabRegistry",
    "canonical_url",
    "readable_text",
]
