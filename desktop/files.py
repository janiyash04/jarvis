"""Bounded text reads, atomic writes, and confirmation-scoped safe deletion."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol
import os
import tempfile
import time

from core import VerificationResult, VerificationStatus
from security.confirmations import ConfirmationManager

from .models import DesktopResult, new_action_id


class RecycleBackend(Protocol):
    def recycle(self, path: Path) -> None: ...


class FileManager:
    def __init__(
        self,
        recycle_backend: RecycleBackend,
        confirmation_manager: ConfirmationManager,
        *,
        max_read_bytes: int = 1_000_000,
    ) -> None:
        self.recycle_backend = recycle_backend
        self.confirmations = confirmation_manager
        self.max_read_bytes = max(1, max_read_bytes)

    _KNOWN_FOLDERS = {
        "desktop": "Desktop",
        "documents": "Documents",
        "downloads": "Downloads",
        "pictures": "Pictures",
        "music": "Music",
        "videos": "Videos",
    }

    @staticmethod
    def resolve(path: str) -> Path:
        if not path or not path.strip():
            raise ValueError("A path is required")
        candidate = Path(path.strip()).expanduser()
        if not candidate.is_absolute():
            # 2026-07-15 bug fix (live-verified): relative paths resolved
            # against the PROCESS CWD -- the jarvis code folder -- so a spoken
            # "Desktop\\test.txt" landed inside jarvis\\desktop\\ (the Python
            # package directory!) instead of the user's Desktop, and the
            # matching delete removed it from there. Anchor relative paths at
            # the user's profile instead, mapping a leading known-folder name
            # (desktop, documents, downloads...) to the real folder and
            # preferring the OneDrive-redirected variant when it exists.
            home = Path.home()
            parts = candidate.parts
            first = parts[0].lower() if parts else ""
            folder = FileManager._KNOWN_FOLDERS.get(first)
            if folder is not None:
                onedrive = home / "OneDrive" / folder
                base = onedrive if onedrive.is_dir() else home / folder
                candidate = base.joinpath(*parts[1:])
            else:
                candidate = home.joinpath(*parts)
        return candidate.resolve()

    def read_text(self, path: str) -> DesktopResult:
        action_id = new_action_id()
        try:
            target = self.resolve(path)
            if not target.exists():
                return DesktopResult.failed(action_id, f"File not found: {target}", error_code="PATH_NOT_FOUND")
            if not target.is_file():
                return DesktopResult.failed(action_id, f"Not a file: {target}", error_code="PATH_NOT_FOUND")
            size = target.stat().st_size
            if size > self.max_read_bytes:
                return DesktopResult.failed(
                    action_id,
                    f"The file is too large to read safely ({size} bytes).",
                    error_code="FILE_TOO_LARGE",
                )
            text = target.read_text(encoding="utf-8", errors="replace")
            return DesktopResult.success(
                action_id,
                f"Read {target}.",
                data={"path": str(target), "content": text, "size_bytes": size},
            )
        except PermissionError as exc:
            return DesktopResult.failed(action_id, "File access was denied.", error_code="PATH_ACCESS_DENIED", error_details=str(exc))
        except Exception as exc:
            return DesktopResult.failed(action_id, "Couldn't read the file.", error_code="FILE_READ_FAILED", error_details=str(exc))

    def atomic_write(self, path: str, content: str) -> DesktopResult:
        action_id = new_action_id()
        started = time.monotonic()
        temporary: Path | None = None
        try:
            target = self.resolve(path)
            if not target.parent.exists():
                return DesktopResult.failed(
                    action_id,
                    f"Parent folder not found: {target.parent}",
                    error_code="PATH_NOT_FOUND",
                )
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="",
                dir=target.parent,
                prefix=f".{target.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temporary = Path(handle.name)
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            staged = temporary.read_text(encoding="utf-8")
            if staged != content:
                raise OSError("Temporary-file read-back did not match requested content")
            os.replace(temporary, target)
            temporary = None
            actual = target.read_text(encoding="utf-8")
            verified = actual == content
            verification = VerificationResult(
                VerificationStatus.VERIFIED if verified else VerificationStatus.NOT_VERIFIED,
                verified,
                "Atomic write matched on final read-back." if verified else "Final read-back did not match.",
                {"path": str(target), "characters": len(content), "atomic_replace": True},
            )
            duration = (time.monotonic() - started) * 1000
            if not verified:
                return DesktopResult.partial(action_id, f"Wrote {target}, but read-back did not match.", verification=verification, error_code="FILE_WRITE_FAILED", duration_ms=duration)
            return DesktopResult.success(
                action_id,
                f"Wrote to {target} atomically and verified it.",
                data={"path": str(target), "characters": len(content), "atomic_replace": True},
                verification=verification,
                duration_ms=duration,
            )
        except PermissionError as exc:
            return DesktopResult.failed(action_id, "File access was denied.", error_code="PATH_ACCESS_DENIED", error_details=str(exc))
        except Exception as exc:
            return DesktopResult.failed(action_id, "Couldn't write the file atomically.", error_code="FILE_WRITE_FAILED", error_details=str(exc))
        finally:
            if temporary is not None and temporary.exists():
                try:
                    temporary.unlink()
                except OSError:
                    pass

    def delete(
        self,
        path: str,
        *,
        confirmation_token: object,
        permanent: bool = False,
    ) -> DesktopResult:
        action_id = new_action_id()
        try:
            target = self.resolve(path)
        except Exception as exc:
            return DesktopResult.failed(action_id, "The delete path is invalid.", error_code="PATH_NOT_FOUND", error_details=str(exc))
        arguments = {"path": str(target), "permanent": permanent}
        decision = self.confirmations.consume(
            confirmation_token,
            action="file.delete",
            target=str(target),
            arguments=arguments,
        )
        if not decision.allowed:
            return DesktopResult.failed(
                action_id,
                "Delete was not authorized for this exact target.",
                error_code=decision.error_code or "CONFIRMATION_REQUIRED",
                error_details=decision.reason,
            )
        if not target.exists():
            return DesktopResult.failed(action_id, f"Path not found: {target}", error_code="PATH_NOT_FOUND")
        try:
            if permanent:
                # Permanent deletion is intentionally limited to one exact file.
                if not target.is_file():
                    return DesktopResult.failed(
                        action_id,
                        "Permanent recursive directory deletion is not supported.",
                        error_code="PERMISSION_DENIED",
                    )
                target.unlink()
                recoverable = False
            else:
                self.recycle_backend.recycle(target)
                recoverable = True
            verified = not target.exists()
            verification = VerificationResult(
                VerificationStatus.VERIFIED if verified else VerificationStatus.NOT_VERIFIED,
                verified,
                "The target no longer exists at its original path." if verified else "The target still exists.",
                {"path": str(target), "recoverable": recoverable},
            )
            if not verified:
                return DesktopResult.partial(action_id, "Deletion could not be verified.", verification=verification, error_code="FILE_DELETE_FAILED")
            return DesktopResult.success(
                action_id,
                "Moved the target to the Recycle Bin." if recoverable else "Permanently deleted the exact file.",
                data={"path": str(target), "recoverable": recoverable},
                verification=verification,
            )
        except Exception as exc:
            return DesktopResult.failed(action_id, "Couldn't delete the target.", error_code="FILE_DELETE_FAILED", error_details=str(exc))
