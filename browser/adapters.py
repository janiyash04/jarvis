"""Embedded, external, and optional automation browser adapters."""

from __future__ import annotations

from typing import Protocol
from urllib.parse import urlparse
import time

from .models import AdapterNavigation, BrowserLocation, new_browser_id


class BrowserAdapter(Protocol):
    name: str
    location: BrowserLocation
    available: bool

    def navigate(self, url: str, *, timeout: float = 5.0) -> AdapterNavigation: ...

    def focus(self, tab_id: str | None, window_handle: int | None) -> bool: ...


class DashboardEmbedAdapter:
    name = "JARVIS WebView"
    location = BrowserLocation.EMBEDDED

    @property
    def available(self) -> bool:
        import dashboard_bridge

        return dashboard_bridge.is_available()

    def navigate(self, url: str, *, timeout: float = 2.0) -> AdapterNavigation:
        import dashboard_bridge

        title = (urlparse(url).hostname or "WEB").upper()
        dashboard_bridge.show_website(url, title)
        deadline = time.monotonic() + max(0.0, timeout)
        state = dashboard_bridge.get_website_state()
        while state.get("status") == "requested" and time.monotonic() < deadline:
            time.sleep(0.02)
            state = dashboard_bridge.get_website_state()
        matched = bool(
            state.get("available")
            and state.get("url") == url
            and state.get("status") == "loaded"
        )
        return AdapterNavigation(
            requested_url=url,
            final_url=url if matched else None,
            location=self.location,
            browser_name=self.name,
            tab_id=new_browser_id("embedtab"),
            window_handle=None,
            title=str(state.get("title") or title),
            navigation_requested=True,
            verified=matched,
            error_code=None if matched else "URL_NAVIGATION_UNVERIFIED",
            message=(
                "The embedded page reported that it loaded."
                if matched
                else "The embedded navigation was requested but did not report a completed load."
            ),
            metadata={"embed_status": state.get("status", "unavailable")},
        )

    def focus(self, tab_id: str | None, window_handle: int | None) -> bool:
        import dashboard_bridge

        state = dashboard_bridge.get_website_state()
        if not state.get("available") or state.get("status") == "closed":
            return False
        dashboard_bridge.show_dashboard()
        return True


class SystemBrowserAdapter:
    name = "System Browser"
    location = BrowserLocation.EXTERNAL
    available = True

    def __init__(self, desktop_manager=None) -> None:
        self._desktop_manager = desktop_manager

    def _desktop(self):
        if self._desktop_manager is None:
            from desktop.runtime import get_desktop_manager

            self._desktop_manager = get_desktop_manager()
        return self._desktop_manager

    @staticmethod
    def _site_label(url: str) -> str:
        host = (urlparse(url).hostname or "").lower()
        if "youtube" in host or host == "youtu.be":
            return "youtube"
        parts = [part for part in host.split(".") if part and part not in {"www", "com", "org", "net", "co"}]
        return parts[0] if parts else host

    @staticmethod
    def _browser_name(title: str) -> str:
        lowered = title.lower()
        for marker, name in (
            ("google chrome", "Google Chrome"),
            ("microsoft edge", "Microsoft Edge"),
            ("mozilla firefox", "Mozilla Firefox"),
            ("brave", "Brave"),
        ):
            if marker in lowered:
                return name
        return "System Browser"

    def navigate(self, url: str, *, timeout: float = 5.0) -> AdapterNavigation:
        desktop = self._desktop()
        handoff = desktop.browser.open(url)
        # 2026-10-08 (live log: "'DesktopResult' object has no attribute
        # 'navigation_requested'"): BrowserHandoff.open returns a DesktopResult
        # whose flag lives in .data, so every external url.open crashed.
        requested = getattr(handoff, "navigation_requested", None)
        if requested is None:
            requested = bool((getattr(handoff, "data", None) or {}).get("navigation_requested"))
        if not requested:
            return AdapterNavigation(
                requested_url=url,
                final_url=None,
                location=self.location,
                browser_name=self.name,
                tab_id=None,
                window_handle=None,
                title=None,
                navigation_requested=False,
                verified=False,
                error_code=handoff.error_code or "BROWSER_NOT_FOUND",
                message=handoff.message,
            )
        label = self._site_label(url)
        deadline = time.monotonic() + max(0.0, timeout)
        matched = None
        while True:
            try:
                windows = desktop.windows.list_windows()
            except Exception:
                windows = ()
            matched = next(
                (window for window in windows if label and label in window.title.lower()),
                None,
            )
            if matched is not None or time.monotonic() >= deadline:
                break
            time.sleep(0.05)
        return AdapterNavigation(
            requested_url=url,
            final_url=None,
            location=self.location,
            browser_name=self._browser_name(matched.title) if matched else self.name,
            tab_id=new_browser_id("externaltab") if matched else None,
            window_handle=matched.handle if matched else None,
            title=matched.title if matched else None,
            navigation_requested=True,
            verified=matched is not None,
            error_code=None if matched else "URL_NAVIGATION_UNVERIFIED",
            message=(
                f"A browser window for {label} is visible."
                if matched
                else "The URL was handed off, but no matching browser window was observed."
            ),
            metadata={"verification_basis": "window_title" if matched else "handoff_only"},
        )

    def focus(self, tab_id: str | None, window_handle: int | None) -> bool:
        if window_handle is None:
            return False
        return self._desktop().windows.focus_and_verify(window_handle).verified


class AutomationController(Protocol):
    def available(self) -> bool: ...
    def navigate(self, url: str, timeout: float) -> dict[str, object]: ...
    def focus(self, tab_id: str) -> bool: ...


class AutomationBrowserAdapter:
    name = "Browser Automation"
    location = BrowserLocation.AUTOMATION

    def __init__(self, controller: AutomationController) -> None:
        self.controller = controller

    @property
    def available(self) -> bool:
        try:
            return bool(self.controller.available())
        except Exception:
            return False

    def navigate(self, url: str, *, timeout: float = 10.0) -> AdapterNavigation:
        try:
            data = self.controller.navigate(url, timeout)
        except Exception as exc:
            return AdapterNavigation(
                requested_url=url,
                final_url=None,
                location=self.location,
                browser_name=self.name,
                tab_id=None,
                window_handle=None,
                title=None,
                navigation_requested=False,
                verified=False,
                error_code="URL_NAVIGATION_FAILED",
                message=str(exc),
            )
        return AdapterNavigation(
            requested_url=url,
            final_url=str(data.get("final_url") or "") or None,
            location=self.location,
            browser_name=str(data.get("browser_name") or self.name),
            tab_id=str(data.get("tab_id") or new_browser_id("autotab")),
            window_handle=int(data["window_handle"]) if data.get("window_handle") else None,
            title=str(data.get("title") or "") or None,
            navigation_requested=bool(data.get("navigation_requested", True)),
            verified=bool(data.get("verified", False)),
            error_code=str(data.get("error_code") or "") or None,
            message=str(data.get("message") or ""),
            metadata={"automation": True},
        )

    def focus(self, tab_id: str | None, window_handle: int | None) -> bool:
        return bool(tab_id and self.controller.focus(tab_id))
