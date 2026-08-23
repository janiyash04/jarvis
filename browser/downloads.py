"""In-memory download lifecycle tracking without implicit file retention."""

from dataclasses import replace
from datetime import datetime, timezone
import threading

from .models import DownloadRecord, DownloadState, new_browser_id


class DownloadTracker:
    def __init__(self) -> None:
        self._records: dict[str, DownloadRecord] = {}
        self._lock = threading.RLock()

    def start(self, url: str, *, filename: str | None = None, target_path: str | None = None) -> DownloadRecord:
        record = DownloadRecord(
            download_id=new_browser_id("download"),
            url=url,
            suggested_filename=filename,
            target_path=target_path,
            state=DownloadState.REQUESTED,
        )
        with self._lock:
            self._records[record.download_id] = record
        return record

    def update(self, download_id: str, *, bytes_received: int, total_bytes: int | None = None) -> DownloadRecord:
        with self._lock:
            current = self._records[download_id]
            updated = replace(
                current,
                state=DownloadState.IN_PROGRESS,
                bytes_received=max(0, bytes_received),
                total_bytes=total_bytes,
            )
            self._records[download_id] = updated
            return updated

    def complete(self, download_id: str, *, target_path: str | None = None) -> DownloadRecord:
        with self._lock:
            current = self._records[download_id]
            updated = replace(
                current,
                state=DownloadState.COMPLETED,
                target_path=target_path or current.target_path,
                completed_at=datetime.now(timezone.utc),
            )
            self._records[download_id] = updated
            return updated

    def fail(self, download_id: str, error: str) -> DownloadRecord:
        with self._lock:
            current = self._records[download_id]
            updated = replace(
                current,
                state=DownloadState.FAILED,
                error=error,
                completed_at=datetime.now(timezone.utc),
            )
            self._records[download_id] = updated
            return updated

    def cancel(self, download_id: str) -> DownloadRecord:
        with self._lock:
            current = self._records[download_id]
            updated = replace(
                current,
                state=DownloadState.CANCELLED,
                completed_at=datetime.now(timezone.utc),
            )
            self._records[download_id] = updated
            return updated

    def get(self, download_id: str) -> DownloadRecord | None:
        with self._lock:
            return self._records.get(download_id)
