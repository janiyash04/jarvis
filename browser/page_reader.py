"""Bounded HTTP page reader that labels all remote content untrusted."""

from __future__ import annotations

from html import unescape
from typing import Protocol
from urllib.parse import urlparse
import ipaddress
import re

from .models import PageContent


class FetchResponse(Protocol):
    url: str
    status_code: int
    text: str
    headers: object
    def raise_for_status(self) -> None: ...


class FetchBackend(Protocol):
    def get(self, url: str, *, headers: dict[str, str], timeout: float) -> FetchResponse: ...


class RequestsFetchBackend:
    def get(self, url: str, *, headers: dict[str, str], timeout: float):
        import requests

        return requests.get(url, headers=headers, timeout=timeout)


def readable_text(html: str) -> tuple[str | None, str]:
    title_match = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
    title = unescape(re.sub(r"\s+", " ", title_match.group(1)).strip()) if title_match else None
    cleaned = re.sub(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ", html)
    cleaned = re.sub(r"(?s)<[^>]+>", " ", cleaned)
    return title, re.sub(r"\s+", " ", unescape(cleaned)).strip()


class PageReader:
    USER_AGENT = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Jarvis/1.0"}

    def __init__(self, backend: FetchBackend | None = None, *, max_chars: int = 3500) -> None:
        self.backend = backend or RequestsFetchBackend()
        self.max_chars = max(100, max_chars)

    @staticmethod
    def _validate_remote(url: str) -> None:
        host = (urlparse(url).hostname or "").lower()
        if host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
            raise ValueError("Local network pages are not available to the web reader")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            return
        if not address.is_global:
            raise ValueError("Private, loopback, and link-local addresses are blocked")

    def read(self, url: str, *, timeout: float = 15.0) -> PageContent:
        from desktop.browser import BrowserHandoff

        normalized = BrowserHandoff.normalize(url)
        self._validate_remote(normalized)
        response = self.backend.get(normalized, headers=self.USER_AGENT, timeout=timeout)
        response.raise_for_status()
        self._validate_remote(str(response.url))
        title, text = readable_text(response.text)
        truncated = len(text) > self.max_chars
        headers = getattr(response, "headers", {}) or {}
        content_type = headers.get("content-type") if hasattr(headers, "get") else None
        if content_type and not any(
            allowed in content_type.lower()
            for allowed in ("text/", "application/json", "application/xml", "application/xhtml")
        ):
            raise ValueError(f"Unsupported page content type: {content_type}")
        return PageContent(
            requested_url=normalized,
            final_url=str(response.url),
            status_code=int(response.status_code),
            title=title,
            text=text[: self.max_chars],
            content_type=content_type,
            truncated=truncated,
            untrusted=True,
        )
