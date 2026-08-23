"""Retrying, verified clipboard operations behind one resource lock."""

from __future__ import annotations

from typing import Protocol
import threading
import time

from core import VerificationResult, VerificationStatus

from .models import DesktopResult, new_action_id


class ClipboardBackend(Protocol):
    def read_text(self) -> str | None: ...
    def write_text(self, text: str) -> None: ...
    def clear(self) -> None: ...


class ClipboardManager:
    def __init__(self, backend: ClipboardBackend, *, retries: int = 3, retry_delay: float = 0.03) -> None:
        self.backend = backend
        self.retries = max(1, retries)
        self.retry_delay = max(0.0, retry_delay)
        self._lock = threading.RLock()

    def _retry(self, operation):
        last = None
        for attempt in range(self.retries):
            try:
                return operation()
            except Exception as exc:
                last = exc
                if attempt + 1 < self.retries:
                    time.sleep(self.retry_delay)
        raise last

    def read(self) -> DesktopResult:
        action_id = new_action_id()
        with self._lock:
            try:
                text = self._retry(self.backend.read_text)
                return DesktopResult.success(
                    action_id,
                    "The clipboard is empty or doesn't contain text." if not text else "Read text from the clipboard.",
                    data={"text": text, "format": "text" if text is not None else None, "empty": not bool(text)},
                )
            except Exception as exc:
                return DesktopResult.failed(action_id, "I couldn't read the clipboard.", error_code="CLIPBOARD_BUSY", error_details=str(exc))

    def write(self, text: str) -> DesktopResult:
        action_id = new_action_id()
        with self._lock:
            try:
                self._retry(lambda: self.backend.write_text(text))
                actual = self._retry(self.backend.read_text)
                verified = actual == text
                verification = VerificationResult(
                    VerificationStatus.VERIFIED if verified else VerificationStatus.NOT_VERIFIED,
                    verified,
                    "Clipboard content matched the requested text." if verified else "Clipboard read-back did not match.",
                    {"characters": len(text)},
                )
                if not verified:
                    return DesktopResult.partial(action_id, "Clipboard write could not be verified.", verification=verification, error_code="CLIPBOARD_BUSY")
                return DesktopResult.success(action_id, "Copied the text to the clipboard.", data={"characters": len(text)}, verification=verification)
            except Exception as exc:
                return DesktopResult.failed(action_id, "I couldn't set the clipboard.", error_code="CLIPBOARD_BUSY", error_details=str(exc))

    def clear(self) -> DesktopResult:
        action_id = new_action_id()
        with self._lock:
            try:
                self._retry(self.backend.clear)
                return DesktopResult.success(action_id, "Clipboard cleared.")
            except Exception as exc:
                return DesktopResult.failed(action_id, "I couldn't clear the clipboard.", error_code="CLIPBOARD_BUSY", error_details=str(exc))
