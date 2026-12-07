"""Browser selection, navigation verification, tabs, reading, and fallback."""

from __future__ import annotations

from urllib.parse import urlparse, urlunparse

from core import ResultStatus, VerificationResult, VerificationStatus

from desktop.browser import BrowserHandoff

from .downloads import DownloadTracker
from .models import (
    AdapterNavigation,
    BrowserLocation,
    BrowserResult,
    BrowserTab,
    new_browser_id,
)
from .page_reader import PageReader
from .policy import BrowserSelector, EmbedPolicy
from .tabs import TabRegistry


def canonical_url(url: str) -> str:
    parsed = urlparse(url)
    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/")
    host = (parsed.hostname or "").lower()
    port = parsed.port
    netloc = host if port is None else f"{host}:{port}"
    return urlunparse((parsed.scheme.lower(), netloc, path, "", parsed.query, ""))


class BrowserManager:
    def __init__(
        self,
        adapters: dict[str, object],
        *,
        embed_policy: EmbedPolicy | None = None,
        page_reader: PageReader | None = None,
        tabs: TabRegistry | None = None,
        downloads: DownloadTracker | None = None,
    ) -> None:
        self.selector = BrowserSelector(adapters, embed_policy)
        self.tabs = tabs or TabRegistry()
        self.page_reader = page_reader or PageReader()
        self.downloads = downloads or DownloadTracker()
        self.session_id = new_browser_id("browser_session")

    @staticmethod
    def normalize(url: str) -> str:
        return BrowserHandoff.normalize(url)

    @staticmethod
    def _verification(normalized: str, navigation) -> VerificationResult:
        if navigation.verified and navigation.final_url:
            exact = canonical_url(normalized) == canonical_url(navigation.final_url)
            return VerificationResult(
                VerificationStatus.VERIFIED if exact else VerificationStatus.INCONCLUSIVE,
                exact,
                "The final URL matches the requested URL." if exact else "The browser opened but redirected to a different URL.",
                {
                    "requested_url": normalized,
                    "final_url": navigation.final_url,
                    "location": navigation.location.value,
                },
                confidence=1.0 if exact else 0.7,
            )
        if navigation.verified:
            return VerificationResult(
                VerificationStatus.VERIFIED,
                True,
                "A matching browser window is visible, though the exact final URL is unavailable.",
                {
                    "requested_url": normalized,
                    "window_handle": navigation.window_handle,
                    "title": navigation.title,
                    "location": navigation.location.value,
                },
                confidence=0.85,
            )
        return VerificationResult(
            VerificationStatus.INCONCLUSIVE,
            False,
            "Navigation was requested but the destination was not observed.",
            {"requested_url": normalized, "location": navigation.location.value},
            confidence=0.4,
        )

    def navigate(self, url: str, *, preference: str = "auto", timeout: float = 5.0) -> BrowserResult:
        try:
            normalized = self.normalize(url)
            adapter = self.selector.select(normalized, preference)
        except ValueError as exc:
            return BrowserResult(ResultStatus.FAILED, str(exc), url, error_code="URL_NAVIGATION_FAILED")
        if adapter is None:
            return BrowserResult(
                ResultStatus.FAILED,
                "No browser adapter is available.",
                url,
                normalized_url=normalized,
                error_code="BROWSER_NOT_FOUND",
            )
        try:
            navigation = adapter.navigate(normalized, timeout=timeout)
        except Exception as exc:
            navigation = AdapterNavigation(
                requested_url=normalized,
                final_url=None,
                location=getattr(adapter, "location", BrowserLocation.EXTERNAL),
                browser_name=getattr(adapter, "name", None),
                tab_id=None,
                window_handle=None,
                title=None,
                navigation_requested=False,
                verified=False,
                error_code="URL_NAVIGATION_FAILED",
                message=str(exc),
            )
        should_fallback = (
            navigation.location is not BrowserLocation.EXTERNAL
            and (
                not navigation.navigation_requested
                or (preference in ("auto", "embedded") and not navigation.verified)
            )
        )
        external = self.selector.adapters.get("external")
        if should_fallback and self.selector._available(external):
            try:
                fallback = external.navigate(normalized, timeout=timeout)
            except Exception:
                fallback = None
            if fallback is not None and fallback.navigation_requested:
                navigation = AdapterNavigation(
                    **{
                        **fallback.__dict__,
                        "metadata": {
                            **fallback.metadata,
                            "fallback_from": getattr(adapter, "name", "unknown"),
                        },
                    }
                )
        verification = self._verification(normalized, navigation)
        tab_id = navigation.tab_id
        if navigation.navigation_requested:
            tab_id = tab_id or new_browser_id("tab")
            self.tabs.upsert(
                BrowserTab(
                    tab_id=tab_id,
                    session_id=self.session_id,
                    requested_url=normalized,
                    current_url=navigation.final_url,
                    title=navigation.title,
                    location=navigation.location,
                    browser_name=navigation.browser_name,
                    window_handle=navigation.window_handle,
                    active=True,
                    verified=verification.verified,
                    metadata=dict(navigation.metadata),
                )
            )
        if not navigation.navigation_requested:
            return BrowserResult(
                ResultStatus.FAILED,
                navigation.message or "Browser navigation failed.",
                url,
                normalized_url=normalized,
                browser_name=navigation.browser_name,
                location=navigation.location,
                navigation_requested=False,
                verification=verification,
                error_code=navigation.error_code or "URL_NAVIGATION_FAILED",
            )
        host = urlparse(normalized).hostname or normalized
        where = navigation.location.value.replace("_", " ")
        if verification.verified:
            message = f"Verified that {host} opened in the {where}."
            status = ResultStatus.SUCCESS
            error_code = None
        else:
            message = f"Sent {host} to the {where}, but couldn't verify the destination."
            status = ResultStatus.PARTIAL
            error_code = navigation.error_code or "URL_NAVIGATION_UNVERIFIED"
        return BrowserResult(
            status,
            message,
            url,
            normalized_url=normalized,
            final_url=navigation.final_url,
            browser_name=navigation.browser_name,
            tab_id=tab_id,
            window_handle=navigation.window_handle,
            location=navigation.location,
            navigation_requested=True,
            verification=verification,
            error_code=error_code,
            metadata=dict(navigation.metadata),
        )

    def focus_tab(self, tab_id: str) -> BrowserResult:
        tab = self.tabs.get(tab_id)
        if tab is None:
            return BrowserResult(ResultStatus.FAILED, "Browser tab not found.", "", error_code="TAB_NOT_FOUND")
        adapter = next(
            (candidate for candidate in self.selector.adapters.values() if getattr(candidate, "location", None) == tab.location),
            None,
        )
        focused = bool(adapter and adapter.focus(tab.tab_id, tab.window_handle))
        if not focused:
            return BrowserResult(
                ResultStatus.FAILED,
                "The browser tab could not be focused.",
                tab.requested_url,
                tab_id=tab_id,
                location=tab.location,
                error_code="WINDOW_FOCUS_FAILED",
            )
        self.tabs.set_active(tab_id)
        return BrowserResult(
            ResultStatus.SUCCESS,
            "Browser tab focused and verified.",
            tab.requested_url,
            final_url=tab.current_url,
            tab_id=tab_id,
            location=tab.location,
            navigation_requested=True,
            verification=VerificationResult(
                VerificationStatus.VERIFIED,
                True,
                "The requested browser tab is active.",
                {"tab_id": tab_id},
            ),
        )

    def read(self, url: str):
        return self.page_reader.read(url)
