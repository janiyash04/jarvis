"""Validated handoff from desktop launch to the later Browser Engine."""

from __future__ import annotations

from typing import Protocol
from urllib.parse import urlparse

from core import VerificationResult, VerificationStatus

from .models import BrowserHandoffResult, DesktopResult, new_action_id


class BrowserBackend(Protocol):
    def open(self, url: str) -> bool: ...


class BrowserHandoff:
    def __init__(self, backend: BrowserBackend) -> None:
        self.backend = backend

    @staticmethod
    def normalize(url: str) -> str:
        candidate = url.strip()
        if not candidate:
            raise ValueError("A URL is required")
        if "://" not in candidate:
            candidate = "https://" + candidate
        parsed = urlparse(candidate)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Only valid HTTP(S) URLs can be handed to a browser")
        try:
            parsed.port
        except ValueError as exc:
            raise ValueError("The URL contains an invalid port") from exc
        return candidate

    def open(self, url: str) -> DesktopResult:
        action_id = new_action_id()
        try:
            normalized = self.normalize(url)
        except ValueError as exc:
            return DesktopResult.failed(action_id, str(exc), error_code="URL_NAVIGATION_FAILED")
        try:
            requested = bool(self.backend.open(normalized))
        except Exception as exc:
            return DesktopResult.failed(action_id, "The browser handoff failed.", error_code="BROWSER_NOT_FOUND", error_details=str(exc))
        handoff = BrowserHandoffResult(
            requested_url=url,
            normalized_url=normalized,
            browser_name=None,
            process_id=None,
            window_handle=None,
            navigation_requested=requested,
            final_url=None,
            verified=False,
        )
        data = {
            "requested_url": handoff.requested_url,
            "normalized_url": handoff.normalized_url,
            "browser_name": handoff.browser_name,
            "process_id": handoff.process_id,
            "window_handle": handoff.window_handle,
            "navigation_requested": handoff.navigation_requested,
            "final_url": handoff.final_url,
            "verified": handoff.verified,
        }
        if not requested:
            return DesktopResult.failed(action_id, "The system browser rejected the URL handoff.", error_code="BROWSER_NOT_FOUND", data=data)
        verification = VerificationResult(
            VerificationStatus.INCONCLUSIVE,
            False,
            "The URL was handed to the browser; final navigation belongs to the Browser Engine.",
            {"normalized_url": normalized},
            confidence=0.5,
        )
        return DesktopResult.partial(
            action_id,
            "Sent the URL to the system browser, but final navigation is not yet verified.",
            data=data,
            verification=verification,
            error_code="URL_NAVIGATION_UNVERIFIED",
        )
