"""Strategy registry for deterministic post-action checks."""

from collections.abc import Callable
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from core.result import VerificationResult, VerificationStatus

from .models import VerificationKind, VerificationRequest


Verifier = Callable[[VerificationRequest], VerificationResult]


def _result(verified: bool, message: str, **evidence: object) -> VerificationResult:
    return VerificationResult(
        VerificationStatus.VERIFIED if verified else VerificationStatus.NOT_VERIFIED,
        verified,
        message,
        evidence,
        1.0 if verified else 0.0,
    )


class VerificationEngine:
    def __init__(self) -> None:
        self._verifiers: dict[VerificationKind, Verifier] = {
            VerificationKind.PROCESS: self._verify_process,
            VerificationKind.URL: self._verify_url,
            VerificationKind.DASHBOARD: self._verify_dashboard,
            VerificationKind.CAMERA: self._verify_boolean_state,
            VerificationKind.FILE: self._verify_file,
            VerificationKind.CLIPBOARD: self._verify_exact,
            VerificationKind.WINDOW_FOCUS: self._verify_exact,
            VerificationKind.VISUAL: self._verify_visual,
        }

    def register(self, kind: VerificationKind, verifier: Verifier) -> None:
        self._verifiers[kind] = verifier

    def verify(self, request: VerificationRequest) -> VerificationResult:
        verifier = self._verifiers.get(request.kind)
        if verifier is None:
            return VerificationResult(
                VerificationStatus.INCONCLUSIVE,
                False,
                f"No verifier is registered for {request.kind.value}.",
                confidence=0.0,
            )
        try:
            return verifier(request)
        except Exception as exc:
            return VerificationResult(
                VerificationStatus.INCONCLUSIVE,
                False,
                f"Verification error: {exc}",
                confidence=0.0,
            )

    @staticmethod
    def _verify_process(request: VerificationRequest) -> VerificationResult:
        pid = request.observed if request.observed is not None else request.expected
        try:
            pid = int(pid)
            os.kill(pid, 0)
            return _result(True, "Process is running.", pid=pid)
        except (TypeError, ValueError, OSError):
            return _result(False, "Process is not running.", pid=pid)

    @staticmethod
    def _normalized_url(value: object) -> str:
        parsed = urlsplit(str(value))
        path = parsed.path.rstrip("/") or "/"
        return urlunsplit(
            (parsed.scheme.lower(), parsed.netloc.lower(), path, parsed.query, "")
        )

    @classmethod
    def _verify_url(cls, request: VerificationRequest) -> VerificationResult:
        if request.observed is None:
            return VerificationResult(
                VerificationStatus.INCONCLUSIVE,
                False,
                "A final browser URL was not available.",
                {"requested_url": str(request.expected)},
                0.0,
            )
        expected = cls._normalized_url(request.expected)
        observed = cls._normalized_url(request.observed)
        return _result(
            expected == observed,
            "Browser reached the requested URL." if expected == observed else "Browser URL differs.",
            requested_url=expected,
            final_url=observed,
        )

    @staticmethod
    def _verify_dashboard(request: VerificationRequest) -> VerificationResult:
        expected = str(request.expected)
        observed = str(request.observed)
        return _result(
            expected == observed,
            "Dashboard state matches." if expected == observed else "Dashboard state differs.",
            expected=expected,
            observed=observed,
        )

    @staticmethod
    def _verify_boolean_state(request: VerificationRequest) -> VerificationResult:
        expected = bool(request.expected)
        observed = bool(request.observed)
        return _result(
            expected == observed,
            "Subsystem state matches." if expected == observed else "Subsystem state differs.",
            expected=expected,
            observed=observed,
        )

    @staticmethod
    def _verify_file(request: VerificationRequest) -> VerificationResult:
        path_value = request.context.get("path")
        if path_value is None:
            return VerificationResult(
                VerificationStatus.INCONCLUSIVE,
                False,
                "File path was not supplied for read-back.",
                confidence=0.0,
            )
        path = Path(str(path_value))
        # 2026-07-15 bug fix (live-verified): a relative path like
        # "Desktop\\hello.txt" must be resolved the same way the write itself
        # resolved it (user-profile anchored, known-folder mapped, OneDrive
        # aware) -- previously this read back CWD-relative, looked in the
        # wrong folder, and reported a SUCCESSFUL write as failed.
        if not path.is_absolute():
            try:
                from desktop.files import FileManager

                path = FileManager.resolve(str(path_value))
            except Exception:
                pass  # fall back to the raw path rather than refuse to verify
        try:
            observed = path.read_text(encoding="utf-8")
        except OSError as exc:
            return _result(False, f"File read-back failed: {exc}", path=str(path))
        expected = str(request.expected)
        return _result(
            observed == expected,
            "File read-back matched." if observed == expected else "File read-back differed.",
            path=str(path),
        )

    @staticmethod
    def _verify_exact(request: VerificationRequest) -> VerificationResult:
        verified = request.expected == request.observed
        return _result(
            verified,
            "Observed value matched." if verified else "Observed value differed.",
        )

    @staticmethod
    def _verify_visual(request: VerificationRequest) -> VerificationResult:
        if request.observed is None:
            return VerificationResult(
                VerificationStatus.NOT_APPLICABLE,
                True,
                "Optional visual verification was not requested.",
            )
        threshold = float(request.context.get("threshold", 0.9))
        score = float(request.observed)
        return _result(
            score >= threshold,
            "Visual confidence passed." if score >= threshold else "Visual confidence was too low.",
            score=score,
            threshold=threshold,
        )
