"""Deterministic browser adapters and fetch responses."""

from __future__ import annotations

from .models import AdapterNavigation, BrowserLocation, new_browser_id


class MockBrowserAdapter:
    def __init__(
        self,
        location: BrowserLocation,
        *,
        verified: bool = True,
        available: bool = True,
        final_url: str | None = None,
    ) -> None:
        self.location = location
        self.name = f"Mock {location.value}"
        self.verified = verified
        self.available = available
        self.final_url = final_url
        self.urls: list[str] = []
        self.focused: list[str | None] = []
        self.fail_request = False

    def navigate(self, url: str, *, timeout: float = 5.0) -> AdapterNavigation:
        self.urls.append(url)
        return AdapterNavigation(
            requested_url=url,
            final_url=self.final_url if self.final_url is not None else (url if self.verified else None),
            location=self.location,
            browser_name=self.name,
            tab_id=new_browser_id("mocktab") if not self.fail_request else None,
            window_handle=123 if self.location is BrowserLocation.EXTERNAL else None,
            title="YouTube - Mock Browser" if "youtube" in url else "Example",
            navigation_requested=not self.fail_request,
            verified=self.verified and not self.fail_request,
            error_code="URL_NAVIGATION_FAILED" if self.fail_request else None,
            message="mock navigation",
        )

    def focus(self, tab_id, window_handle):
        self.focused.append(tab_id)
        return True


class MockFetchResponse:
    def __init__(
        self,
        text: str,
        *,
        url: str = "https://example.com/final",
        status_code: int = 200,
        content_type: str = "text/html",
    ) -> None:
        self.text = text
        self.url = url
        self.status_code = status_code
        self.headers = {"content-type": content_type}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class MockFetchBackend:
    def __init__(self, response: MockFetchResponse) -> None:
        self.response = response
        self.requests = []

    def get(self, url, *, headers, timeout):
        self.requests.append((url, headers, timeout))
        return self.response
