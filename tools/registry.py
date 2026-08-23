"""Thread-safe tool registry with bounded execution history."""

from collections import deque
from collections.abc import Callable, Collection
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import threading
import time

from core.ids import new_task_id
from core.result import Result, ResultStatus, VerificationResult, VerificationStatus

from .models import (
    CancellationToken,
    PermissionLevel,
    ToolMetadata,
    ToolResult,
    VerificationStrategy,
)


class DuplicateToolError(ValueError):
    pass


class ToolNotFoundError(KeyError):
    pass


ToolCallable = Callable[..., object]
ToolVerifier = Callable[[dict[str, object], object], VerificationResult]
ResultAdapter = Callable[[object], Result]
PermissionAuthorizer = Callable[[ToolMetadata, dict[str, object], object | None], object]
AuditSink = Callable[[ToolMetadata, dict[str, object], ToolResult], None]


@dataclass(frozen=True)
class _ToolDefinition:
    metadata: ToolMetadata
    function: ToolCallable
    verifier: ToolVerifier | None
    result_adapter: ResultAdapter


_FAILURE_PREFIXES = (
    "couldn't",
    "could not",
    "failed",
    "error",
    "unknown",
    "i can't",
    "i couldn't",
)


def adapt_legacy_result(value: object) -> Result:
    """Convert existing string-returning actions without hiding failures."""
    if isinstance(value, Result):
        return value
    if isinstance(value, ToolResult):
        return Result(
            status=value.status,
            message=value.message,
            data=value.data,
            error_code=value.error_code,
            error_details=value.error_details,
            verification=value.verification,
            duration_ms=value.duration_ms,
        )
    message = str(value)
    lowered = message.strip().lower()
    if lowered.startswith(_FAILURE_PREFIXES):
        return Result.failed(message, error_code="LEGACY_TOOL_FAILED")
    if "not confirmed" in lowered or "skipped" in lowered:
        return Result(ResultStatus.SKIPPED, message)
    return Result.success(message, data={"legacy_output": value})


class ToolRegistry:
    def __init__(
        self,
        *,
        history_limit: int = 200,
        permission_authorizer: PermissionAuthorizer | None = None,
        audit_sink: AuditSink | None = None,
    ) -> None:
        if history_limit <= 0:
            raise ValueError("history_limit must be greater than zero")
        self._tools: dict[str, _ToolDefinition] = {}
        self._history: deque[ToolResult] = deque(maxlen=history_limit)
        self._lock = threading.RLock()
        self._permission_authorizer = permission_authorizer or (
            lambda metadata, arguments, confirmation_token: True
        )
        self._audit_sink = audit_sink

    def register(
        self,
        metadata: ToolMetadata,
        function: ToolCallable,
        *,
        verifier: ToolVerifier | None = None,
        result_adapter: ResultAdapter = adapt_legacy_result,
    ) -> None:
        with self._lock:
            if metadata.name in self._tools:
                raise DuplicateToolError(f"Tool is already registered: {metadata.name}")
            self._tools[metadata.name] = _ToolDefinition(
                metadata=metadata,
                function=function,
                verifier=verifier,
                result_adapter=result_adapter,
            )

    def unregister(self, name: str) -> bool:
        with self._lock:
            return self._tools.pop(name, None) is not None

    def metadata(self, name: str) -> ToolMetadata:
        with self._lock:
            definition = self._tools.get(name)
        if definition is None:
            raise ToolNotFoundError(name)
        return definition.metadata

    def list_tools(self) -> tuple[ToolMetadata, ...]:
        with self._lock:
            return tuple(item.metadata for item in self._tools.values())

    def history(self, *, tool_name: str | None = None) -> tuple[ToolResult, ...]:
        with self._lock:
            entries = tuple(self._history)
        if tool_name is None:
            return entries
        return tuple(entry for entry in entries if entry.tool_name == tool_name)

    def execute(
        self,
        tool_name: str,
        *,
        cancellation_token: CancellationToken | None = None,
        allowed_permissions: Collection[PermissionLevel] | None = None,
        confirmation_token: object | None = None,
        **arguments: object,
    ) -> ToolResult:
        with self._lock:
            definition = self._tools.get(tool_name)
        if definition is None:
            raise ToolNotFoundError(tool_name)

        metadata = definition.metadata
        token = cancellation_token or CancellationToken()
        started_at = datetime.now(timezone.utc)
        started = time.perf_counter()

        if token.cancelled:
            return self._record(metadata, arguments, self._terminal_result(
                metadata, started_at, started, ResultStatus.CANCELLED,
                "Tool execution was cancelled before it started.",
                error_code="CANCELLED", cancellation_requested=True,
            ))

        explicitly_allowed = (
            allowed_permissions is None
            or metadata.permission in allowed_permissions
        )
        try:
            decision = self._permission_authorizer(
                metadata,
                dict(arguments),
                confirmation_token,
            )
            authorized = bool(getattr(decision, "allowed", decision))
            denial_code = str(getattr(decision, "error_code", "PERMISSION_DENIED"))
            denial_reason = str(
                getattr(decision, "reason", "Tool permission was not granted.")
            )
        except Exception as exc:
            return self._record(metadata, arguments, self._terminal_result(
                metadata,
                started_at,
                started,
                ResultStatus.FAILED,
                "Tool permission evaluation failed.",
                error_code="PERMISSION_CHECK_FAILED",
                error_details=str(exc),
            ))
        if not explicitly_allowed or not authorized:
            return self._record(metadata, arguments, self._terminal_result(
                metadata, started_at, started, ResultStatus.FAILED,
                denial_reason,
                error_code=denial_code,
            ))

        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"tool-{tool_name}")
        future = executor.submit(definition.function, **arguments)
        try:
            raw = future.result(timeout=metadata.timeout_seconds)
        except TimeoutError:
            token.cancel()
            future.cancel()
            executor.shutdown(wait=False, cancel_futures=True)
            return self._record(metadata, arguments, self._terminal_result(
                metadata, started_at, started, ResultStatus.FAILED,
                f"Tool exceeded its {metadata.timeout_seconds:g}-second timeout.",
                error_code="TIMEOUT", timed_out=True, cancellation_requested=True,
            ))
        except Exception as exc:
            executor.shutdown(wait=False, cancel_futures=True)
            return self._record(metadata, arguments, self._terminal_result(
                metadata, started_at, started, ResultStatus.FAILED,
                f"Tool raised {type(exc).__name__}.", error_code="TOOL_EXCEPTION",
                error_details=str(exc), cancellation_requested=token.cancelled,
            ))
        else:
            executor.shutdown(wait=True)

        try:
            outcome = definition.result_adapter(raw)
        except Exception as exc:
            return self._record(metadata, arguments, self._terminal_result(
                metadata,
                started_at,
                started,
                ResultStatus.FAILED,
                "Tool result could not be normalized.",
                error_code="RESULT_ADAPTER_FAILED",
                error_details=str(exc),
                cancellation_requested=token.cancelled,
            ))
        verification = outcome.verification
        if definition.verifier is not None and outcome.status is ResultStatus.SUCCESS:
            try:
                verification = definition.verifier(dict(arguments), raw)
            except Exception as exc:
                verification = VerificationResult(
                    VerificationStatus.INCONCLUSIVE,
                    False,
                    f"Verification failed: {exc}",
                    confidence=0.0,
                )
        elif verification is None and outcome.status is ResultStatus.SUCCESS:
            verification = self._default_verification(metadata)

        status = outcome.status
        if (
            status is ResultStatus.SUCCESS
            and verification is not None
            and not verification.verified
        ):
            status = ResultStatus.PARTIAL
        result = ToolResult(
            execution_id=new_task_id(),
            tool_name=tool_name,
            status=status,
            message=outcome.message,
            data=outcome.data,
            error_code=outcome.error_code,
            error_details=outcome.error_details,
            verification=verification,
            duration_ms=(time.perf_counter() - started) * 1000,
            started_at=started_at,
            completed_at=datetime.now(timezone.utc),
            cancellation_requested=token.cancelled,
            permission=metadata.permission,
            owner=metadata.owner,
        )
        return self._record(metadata, arguments, result)

    def _terminal_result(
        self,
        metadata: ToolMetadata,
        started_at: datetime,
        started: float,
        status: ResultStatus,
        message: str,
        *,
        error_code: str,
        error_details: str | None = None,
        timed_out: bool = False,
        cancellation_requested: bool = False,
    ) -> ToolResult:
        return ToolResult(
            execution_id=new_task_id(), tool_name=metadata.name, status=status,
            message=message, error_code=error_code, error_details=error_details,
            duration_ms=(time.perf_counter() - started) * 1000,
            started_at=started_at, completed_at=datetime.now(timezone.utc),
            timed_out=timed_out, cancellation_requested=cancellation_requested,
            permission=metadata.permission, owner=metadata.owner,
        )

    def _record(
        self,
        metadata: ToolMetadata,
        arguments: dict[str, object],
        result: ToolResult,
    ) -> ToolResult:
        history_result = result
        if result.permission in {PermissionLevel.SENSITIVE, PermissionLevel.DESTRUCTIVE}:
            history_result = replace(
                result,
                message="Sensitive tool result redacted from execution history.",
                data={"redacted": True} if result.data else {},
                error_details="[redacted]" if result.error_details else None,
            )
        with self._lock:
            self._history.append(history_result)
        if self._audit_sink is not None:
            try:
                self._audit_sink(metadata, dict(arguments), history_result)
            except Exception:
                # Audit failures never rewrite the action result. Milestone 4's
                # health checks surface the sink failure separately.
                pass
        return result

    @staticmethod
    def _default_verification(metadata: ToolMetadata) -> VerificationResult:
        if metadata.verification_strategy is VerificationStrategy.NOT_APPLICABLE:
            return VerificationResult(
                VerificationStatus.NOT_APPLICABLE,
                True,
                "No external verification is required for this tool.",
            )
        if metadata.verification_strategy is VerificationStrategy.RETURN_VALUE:
            return VerificationResult(
                VerificationStatus.VERIFIED,
                True,
                "The tool returned a successful structured value.",
            )
        return VerificationResult(
            VerificationStatus.NOT_VERIFIED,
            False,
            f"{metadata.verification_strategy.value} verification is not implemented yet.",
            confidence=0.0,
        )
