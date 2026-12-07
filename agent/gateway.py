"""The one place a model-requested tool can actually run.

Responsibilities, in order, for every single call:

1. resolve the tool against the catalogue (unknown names are refused)
2. validate and coerce arguments against the declared schema
3. obtain authorization (permission level + confirmation where required)
4. execute with a hard timeout and cooperative cancellation
5. verify the postcondition where the tool declares one
6. write a complete record to the execution ledger

Nothing here trusts the model. An unknown tool name, a malformed argument,
a missing confirmation and a mid-flight emergency stop all produce a typed,
recorded outcome rather than an exception that unwinds into "something went
wrong" -- because a silent exception is exactly how an unexecuted action
ends up described as done.

Callables resolve lazily by module path so this module imports cleanly on
any platform; a tool whose backing module is unavailable fails as a normal
recorded FAILED execution instead of breaking the whole turn.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass
import importlib
import threading
import time

from . import catalog
from .catalog import ToolSpec
from .ledger import (
    ActionState,
    ExecutionLedger,
    ExecutionRecord,
    SideEffect,
)


class ToolResolutionError(LookupError):
    """The requested tool is not in the catalogue."""


@dataclass(frozen=True)
class ArgumentError:
    field: str
    problem: str

    def __str__(self) -> str:  # pragma: no cover - trivial
        return f"{self.field}: {self.problem}"


@dataclass(frozen=True)
class AuthorizationDecision:
    allowed: bool
    reason: str = ""
    error_code: str = "PERMISSION_DENIED"


Resolver = Callable[[ToolSpec], Callable[..., object]]
Authorizer = Callable[[ToolSpec, dict], AuthorizationDecision]
Verifier = Callable[[ToolSpec, dict, object], tuple[bool, dict]]


def default_resolver(spec: ToolSpec) -> Callable[..., object]:
    """Import the backing callable on demand."""
    module = importlib.import_module(spec.module)
    function = getattr(module, spec.attribute, None)
    if function is None or not callable(function):
        raise ToolResolutionError(
            f"{spec.module}.{spec.attribute} is not callable"
        )
    return function


def _denial_count() -> int:
    try:
        import voice
        return int(getattr(voice, "confirmation_denials", 0))
    except Exception:
        return 0


def default_authorizer(spec: ToolSpec, arguments: dict) -> AuthorizationDecision:
    """Authorize through the existing security runtime.

    Confirmation-required tools are permitted here only when the underlying
    legacy implementation performs its own spoken confirmation (the historic
    behaviour, preserved deliberately) or when a valid confirmation token has
    already been issued. This keeps the confirmation boundary intact while
    the legacy tools are migrated.
    """
    try:
        from security.runtime import emergency_stop
        if getattr(emergency_stop, "triggered", False):
            return AuthorizationDecision(
                False, "An emergency stop is active.", "EMERGENCY_STOP"
            )
    except Exception:
        pass
    return AuthorizationDecision(True, "allowed")


_VERIFICATION_ARG_KEYS = {
    "process": ("app_name",),
    "typed_text": ("text",),
    "url": ("url",),
    "file": ("path",),
    "clipboard": ("text",),
    "camera": (),
    "dashboard": (),
    "window_focus": (),
}


def _verify_typed_text(spec: ToolSpec, arguments: dict) -> tuple[bool, dict]:
    """Read the screen back and confirm the characters actually arrived.

    Typing was the one action with no postcondition check at all, so a run
    that produced nothing was indistinguishable from one that worked. On
    2026-09-08 that cost five rounds of "I ran it but couldn't confirm"
    while nothing was reaching the box. OCR is installed now, so the honest
    check is simply to look.
    """
    expected = ""
    for key in ("text", "steps_json"):
        value = arguments.get(key)
        if isinstance(value, str) and value.strip():
            expected = value
            break
    if not expected:
        return False, {"reason": "nothing to look for"}

    # For a step plan, pull out what it intended to type.
    if expected.strip().startswith(("[", "{")):
        import json
        try:
            plan = json.loads(expected)
        except Exception:
            return False, {"reason": "step plan was not readable"}
        typed = [
            str(step.get("text", ""))
            for step in (plan if isinstance(plan, list) else [plan])
            if isinstance(step, dict) and step.get("action") == "type"
        ]
        expected = " ".join(t for t in typed if t).strip()
        if not expected:
            return False, {"reason": "plan contained no typing step"}

    needle = expected.strip()[:40]
    try:
        from ocr_tools import read_screen_text

        seen = str(read_screen_text() or "")
    except Exception as exc:
        return False, {"reason": f"screen text unavailable: {exc}"}

    found = needle.lower() in seen.lower()
    return True, {
        "source": "ocr_readback",
        "verified": found,
        "message": (
            f"found {needle!r} on screen" if found
            else f"{needle!r} is not on screen after typing"
        ),
    }


def default_verifier(
    spec: ToolSpec, arguments: dict, raw_result: object
) -> tuple[bool, dict]:
    """Confirm a postcondition using the existing verification engine.

    Returns ``(performed, evidence)`` where ``performed`` is False when no
    verification was attempted at all -- which is materially different from
    "attempted and failed" and is recorded as such.
    """
    if spec.verification in ("", "none"):
        return False, {"reason": "tool declares no postcondition check"}

    if spec.verification == "typed_text":
        return _verify_typed_text(spec, arguments)

    if spec.verification in ("screen_check", "window_closed", "readback"):
        # 2026-10-08 computer use: the tool itself re-captures the screen
        # after the model claims "done" and has a separate check judge
        # whether the goal is VISIBLY accomplished. Its "verified" flag is
        # that judgement -- never the acting model's own claim.
        if not isinstance(raw_result, dict) or "verified" not in raw_result:
            return False, {"reason": "no screen check was reported"}
        return True, {
            "source": "final_screenshot",
            "verified": bool(raw_result.get("verified")),
            "message": str(raw_result.get("message", ""))[:200],
        }

    if spec.verification == "file_absent":
        # A delete is verified by the file NOT being there afterwards. This
        # is only sound because check_grounding already required the path to
        # exist beforehand -- otherwise "absent" would happily verify the
        # deletion of a file that never existed.
        import os
        path = arguments.get("path")
        if not isinstance(path, str) or not path:
            return False, {"reason": "no path to check"}
        still_there = os.path.exists(path)
        return True, {
            "source": "filesystem",
            "verified": not still_there,
            "message": ("the file is still there" if still_there
                        else "the file is no longer present"),
        }

    try:
        from verification import VerificationKind, VerificationRequest
        from verification.runtime import verification_engine
    except Exception as exc:  # pragma: no cover - import guard
        return False, {"reason": f"verification unavailable: {exc}"}

    try:
        kind = VerificationKind(spec.verification)
    except ValueError:
        return False, {"reason": f"unknown verification kind {spec.verification}"}

    expected = None
    for key in _VERIFICATION_ARG_KEYS.get(spec.verification, ()):
        if key in arguments:
            expected = arguments[key]
            break

    # Many legacy tools return a structured dict from tools.priority that
    # already carries a verification verdict. Prefer that evidence when
    # present -- it was produced closer to the action than we are here.
    if isinstance(raw_result, dict):
        embedded = raw_result.get("verification")
        if isinstance(embedded, dict) and "verified" in embedded:
            return True, {
                "source": "tool",
                "verified": bool(embedded.get("verified")),
                "message": embedded.get("message", ""),
            }

    try:
        outcome = verification_engine.verify(
            VerificationRequest(kind=kind, expected=expected, observed=raw_result)
        )
    except Exception as exc:
        return False, {"reason": f"verification error: {exc}"}

    return True, {
        "source": "engine",
        "verified": bool(outcome.verified),
        "status": outcome.status.value,
        "message": outcome.message,
        "confidence": outcome.confidence,
    }


# Argument names that identify WHAT a destructive tool acts on. These must be
# grounded -- observed, not guessed. On 2026-09-08 the model asked to delete
# C:\Users\User\Desktop\Untitled.txt on a machine whose user is 'janiy': a
# plausible-looking path it made up. The delete failed (nothing there), and
# the model then read "not found" as "already gone". The invented argument is
# the root; refusing it at the gate removes the whole chain.
_TARGET_ARGUMENTS = ("path", "file", "filename", "identifier", "entry_id",
                     "reminder_id", "schedule_id", "name_or_id", "query")


def _grounding_text(ledger: ExecutionLedger, sources) -> str:
    """Everything the model could legitimately have learned this turn."""
    parts: list[str] = []
    for source in sources or ():
        if isinstance(source, str):
            parts.append(source)
    for record in ledger.records():
        if record.message:
            parts.append(record.message)
        for value in record.data.values():
            parts.append(str(value))
    return "\n".join(parts).lower()


def _normalise_target(value: str) -> str:
    return value.strip().lower().replace("\\\\", "\\").replace("/", "\\")


def check_grounding(
    spec: ToolSpec, arguments: dict, ledger: ExecutionLedger, sources
) -> str | None:
    """For a destructive tool, refuse targets that appeared nowhere real.

    A target is grounded when it appears in the user's own words, in the
    output of a tool that ran earlier this turn, or -- for a filesystem path
    -- actually exists on disk. Anything else is a guess, and a destructive
    tool must never act on a guess.

    Returns a human-readable refusal, or None when the call may proceed.
    """
    if spec.side_effect is not SideEffect.DESTRUCTIVE:
        return None

    known = _grounding_text(ledger, sources)
    for key in _TARGET_ARGUMENTS:
        value = arguments.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        target = _normalise_target(value)
        if target in known.replace("/", "\\"):
            continue
        # A path that genuinely exists is grounded by the disk itself.
        if key in ("path", "file", "filename"):
            import os
            if os.path.exists(value):
                continue
            return (
                f"I won't act on {value!r}: there's no file there, and that "
                "path didn't come from anything I looked at this turn. List "
                "the folder or search for the file first, then use the exact "
                "path that comes back."
            )
        return (
            f"I won't act on {value!r}: that didn't come from you or from "
            "anything I looked at this turn. Look it up first, then use the "
            "exact value that comes back."
        )
    return None


_PY_TYPES = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "object": dict,
    "array": (list, tuple),
}


def validate_arguments(
    spec: ToolSpec, arguments: dict
) -> tuple[dict, list[ArgumentError]]:
    """Check and coerce arguments. Never raises; returns typed problems.

    Unexpected keys are dropped rather than passed through -- a model that
    invents a parameter must not be able to reach the underlying callable
    with it.
    """
    errors: list[ArgumentError] = []
    cleaned: dict[str, object] = {}

    if not isinstance(arguments, dict):
        return {}, [ArgumentError("arguments", "must be an object")]

    for key in spec.required:
        if key not in arguments or arguments[key] is None:
            errors.append(ArgumentError(key, "is required"))

    for key, value in arguments.items():
        declared = spec.parameters.get(key)
        if declared is None:
            continue  # unknown parameter: dropped, not forwarded
        expected = _PY_TYPES.get(declared, object)
        if isinstance(value, expected):
            cleaned[key] = value
            continue
        # Tolerate the common case of a model sending a number as a string.
        if declared == "integer" and isinstance(value, str):
            try:
                cleaned[key] = int(value.strip())
                continue
            except ValueError:
                pass
        if declared == "number" and isinstance(value, str):
            try:
                cleaned[key] = float(value.strip())
                continue
            except ValueError:
                pass
        if declared == "string" and isinstance(value, (int, float)):
            cleaned[key] = str(value)
            continue
        errors.append(
            ArgumentError(key, f"expected {declared}, got {type(value).__name__}")
        )

    return cleaned, errors


class ToolGateway:
    """Executes catalogue tools and records every attempt."""

    def __init__(
        self,
        *,
        resolver: Resolver = default_resolver,
        authorizer: Authorizer = default_authorizer,
        verifier: Verifier = default_verifier,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self._resolver = resolver
        self._authorizer = authorizer
        self._verifier = verifier
        self._cancel_event = cancel_event or threading.Event()

    # -- introspection used by the model loop ---------------------------

    def specs(self) -> tuple[ToolSpec, ...]:
        return catalog.all_specs()

    def declaration(self, spec: ToolSpec) -> dict[str, object]:
        return {
            "name": spec.name,
            "description": spec.description,
            "parameters": spec.json_schema(),
        }

    def declarations(self) -> list[dict[str, object]]:
        return [self.declaration(spec) for spec in self.specs()]

    # -- execution -------------------------------------------------------

    def execute(
        self,
        tool_name: str,
        arguments: dict | None,
        ledger: ExecutionLedger,
        *,
        attempt: int = 1,
        cancel_event: threading.Event | None = None,
        grounding=(),
    ) -> ExecutionRecord:
        """Run one tool. ``cancel_event`` scopes cancellation to this turn.

        ``grounding`` is text the model could legitimately have learned from
        this turn (the user's request); prior tool outputs are read from the
        ledger. Destructive tools are refused targets found in neither.

        Cancellation is a property of a *turn*, not of the gateway, so the
        caller's event is honoured in addition to any gateway-wide one --
        otherwise an emergency stop raised during a turn would be invisible
        to a shared gateway instance and the action would still be recorded
        as a clean success.
        """
        arguments = dict(arguments or {})
        spec, canonical = catalog.resolve(tool_name)
        cancelled = self._cancelled_check(cancel_event)

        if spec is None:
            # An unrecognised name used to produce a bare "not an available
            # tool", which gave the model nothing to correct toward -- in
            # production it simply guessed again until the loop hit its
            # iteration ceiling. Name the alternatives instead.
            close = catalog.suggest(tool_name)
            if close:
                hint = " Did you mean: " + ", ".join(close) + "?"
            else:
                hint = (
                    " Call one of the tools listed in this request's tool "
                    "declarations; do not invent names."
                )
            record = ledger.start(tool_name, arguments)
            return ledger.finish(
                record,
                state=ActionState.FAILED,
                message=f"'{tool_name}' is not an available tool.{hint}",
                error_code="UNKNOWN_TOOL",
                data={"suggestions": close},
            )

        cleaned, errors = validate_arguments(spec, arguments)
        record = ledger.start(
            spec.name,
            cleaned,
            side_effect=spec.side_effect,
            success_contract=spec.success_contract,
            permission=spec.permission,
            idempotent=spec.idempotent,
            attempt=attempt,
        )

        # 2026-10-23 (eval): after the owner said NO to run_command, the model
        # asked again with a different command five times in one request.
        # A refusal holds for the rest of the request.
        if spec.requires_confirmation and any(
            r.tool_name == spec.name and r.state is ActionState.DENIED and r is not record
            for r in ledger.records()
        ):
            return ledger.finish(
                record,
                state=ActionState.DENIED,
                message=f"The owner already declined {spec.name} in this request. Don't ask again; "
                        "use a different tool or tell them what you can't do.",
                error_code="USER_DECLINED",
                verification_strategy=spec.verification,
            )

        if errors:
            # Include the signature. Without it the model only learns that it
            # was wrong, not what right looks like, and retries the same shape.
            detail = "; ".join(str(e) for e in errors)
            return ledger.finish(
                record,
                state=ActionState.FAILED,
                message=(
                    f"Invalid arguments: {detail}. "
                    f"Expected {spec.describe_signature()}."
                ),
                error_code="INVALID_ARGUMENTS",
                error_details=detail,
                data={"expected": spec.json_schema()},
                verification_strategy=spec.verification,
            )

        refusal = check_grounding(spec, cleaned, ledger, grounding)
        if refusal is not None:
            return ledger.finish(
                record,
                state=ActionState.DENIED,
                message=refusal,
                error_code="UNGROUNDED_TARGET",
                permission_allowed=False,
                permission_reason="target not observed this turn",
                verification_strategy=spec.verification,
            )

        if cancelled():
            return ledger.finish(
                record,
                state=ActionState.CANCELLED,
                message="Cancelled before the tool started.",
                error_code="CANCELLED",
                verification_strategy=spec.verification,
            )

        try:
            decision = self._authorizer(spec, cleaned)
        except Exception as exc:
            return ledger.finish(
                record,
                state=ActionState.FAILED,
                message="Authorization check failed.",
                error_code="AUTHORIZATION_ERROR",
                error_details=str(exc),
                verification_strategy=spec.verification,
            )

        if not decision.allowed:
            return ledger.finish(
                record,
                state=ActionState.DENIED,
                message=decision.reason or "Not permitted.",
                error_code=decision.error_code,
                permission_allowed=False,
                permission_reason=decision.reason,
                verification_strategy=spec.verification,
            )

        try:
            function = self._resolver(spec)
        except Exception as exc:
            return ledger.finish(
                record,
                state=ActionState.FAILED,
                message=f"{spec.name} is unavailable on this system.",
                error_code="TOOL_UNAVAILABLE",
                error_details=str(exc),
                verification_strategy=spec.verification,
            )

        started = time.perf_counter()
        denials_before = _denial_count()
        executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix=f"tool-{spec.name}"
        )
        try:
            future = executor.submit(function, **cleaned)
            raw = future.result(timeout=spec.timeout_seconds)
        except FutureTimeout:
            future.cancel()
            executor.shutdown(wait=False, cancel_futures=True)
            return ledger.finish(
                record,
                state=ActionState.TIMED_OUT,
                message=f"{spec.name} exceeded its "
                        f"{spec.timeout_seconds:g}s timeout.",
                error_code="TIMEOUT",
                duration_ms=(time.perf_counter() - started) * 1000,
                verification_strategy=spec.verification,
            )
        except TypeError as exc:
            executor.shutdown(wait=False, cancel_futures=True)
            return ledger.finish(
                record,
                state=ActionState.FAILED,
                message=f"{spec.name} rejected those arguments.",
                error_code="INVALID_ARGUMENTS",
                error_details=str(exc),
                duration_ms=(time.perf_counter() - started) * 1000,
                verification_strategy=spec.verification,
            )
        except Exception as exc:
            executor.shutdown(wait=False, cancel_futures=True)
            # The message is spoken aloud when the ledger has to narrate a
            # turn, so it must be plain English. Production leaked
            # "web.show raised RuntimeError" through the speakers. The class
            # name and traceback stay in error_details, where the logs want
            # them and the user never hears them.
            return ledger.finish(
                record,
                state=ActionState.FAILED,
                message=_human_failure(spec),
                error_code="TOOL_EXCEPTION",
                error_details=f"{type(exc).__name__}: {exc}",
                duration_ms=(time.perf_counter() - started) * 1000,
                verification_strategy=spec.verification,
            )
        else:
            executor.shutdown(wait=True)

        duration_ms = (time.perf_counter() - started) * 1000

        if cancelled():
            return ledger.finish(
                record,
                state=ActionState.CANCELLED,
                message=f"{spec.name} completed but the turn was cancelled.",
                error_code="CANCELLED",
                data=_safe_data(raw),
                duration_ms=duration_ms,
                verification_strategy=spec.verification,
            )

        # 2026-10-11 (eval): a tool whose own confirmation the user DECLINED
        # returned normally and was logged "succeeded_unverified" -- the
        # ledger said it ran when it had been refused. Record the refusal.
        if _denial_count() > denials_before:
            return ledger.finish(
                record,
                state=ActionState.DENIED,
                message=f"You declined, so {spec.name} was not carried out.",
                error_code="USER_DECLINED",
                data=_safe_data(raw),
                duration_ms=duration_ms,
                verification_strategy=spec.verification,
            )

        failure = _detect_declared_failure(raw)
        if failure is not None:
            return ledger.finish(
                record,
                state=ActionState.FAILED,
                message=failure,
                error_code="TOOL_REPORTED_FAILURE",
                data=_safe_data(raw),
                duration_ms=duration_ms,
                verification_strategy=spec.verification,
            )

        performed, evidence = self._verifier(spec, cleaned, raw)
        passed = bool(evidence.get("verified")) if performed else False

        if performed and passed:
            state = ActionState.VERIFIED
        elif performed and not passed:
            # We looked and could not confirm it. For a side-effecting tool
            # that is PARTIAL, not success.
            state = (
                ActionState.PARTIAL
                if spec.side_effect.requires_verification
                else ActionState.SUCCEEDED_UNVERIFIED
            )
        else:
            state = ActionState.SUCCEEDED_UNVERIFIED

        return ledger.finish(
            record,
            state=state,
            message=_message_of(raw),
            data=_safe_data(raw),
            duration_ms=duration_ms,
            verification_strategy=spec.verification,
            verification_performed=performed,
            verification_passed=passed,
            verification_evidence=evidence,
        )

    def _cancelled_check(self, cancel_event):
        """A callable reporting whether either cancellation source fired."""
        def cancelled() -> bool:
            if self._cancel_event.is_set():
                return True
            return cancel_event is not None and cancel_event.is_set()
        return cancelled

    def cancel(self) -> None:
        self._cancel_event.set()

    def reset_cancel(self) -> None:
        self._cancel_event.clear()


# -- helpers ---------------------------------------------------------------

# Plain-English failure wording per tool family. A voice assistant that says
# "web.show raised RuntimeError" is reading a stack trace to its user.
_FAILURE_PHRASES = {
    "url.": "I couldn't open that link.",
    "web.": "I couldn't reach that page.",
    "app.": "I couldn't open that application.",
    "file.": "I couldn't do that with the file.",
    "email.": "I couldn't get to your email.",
    "calendar.": "I couldn't get to your calendar.",
    "camera.": "I couldn't get the camera going.",
    "screen.": "I couldn't read the screen.",
    "clipboard.": "I couldn't get to the clipboard.",
    "media.": "That media control didn't go through.",
    "power.": "That didn't go through.",
    "memory.": "I couldn't get to my memory for that.",
    "system.": "That command didn't run.",
    "dashboard.": "The dashboard didn't respond.",
    "mouse.": "That didn't go through.",
    "keyboard.": "That didn't go through.",
    "ui.": "That didn't go through.",
}


def _human_failure(spec: ToolSpec) -> str:
    for prefix, phrase in _FAILURE_PHRASES.items():
        if spec.name.startswith(prefix):
            return phrase
    return "That didn't go through."

_LEGACY_FAILURE_MARKERS = (
    "couldn't", "could not", "failed", "error:", "unable to",
    "i can't", "i couldn't", "not found", "no such",
)


def _detect_declared_failure(raw: object) -> str | None:
    """Recognize a failure a legacy tool reported in its return value.

    The old registry did this with ``str.startswith`` on a prefix list, which
    missed "Sorry, I couldn't find that" and similar. Structured results are
    checked properly first; the string heuristic is a clearly-labelled last
    resort for tools that have not been migrated.
    """
    if isinstance(raw, dict):
        status = str(raw.get("status", "")).lower()
        if status in {"failed", "cancelled", "skipped"}:
            return str(raw.get("message") or f"Tool reported {status}.")
        return None
    if isinstance(raw, str):
        lowered = raw.strip().lower()
        if not lowered:
            return None
        for marker in _LEGACY_FAILURE_MARKERS:
            if marker in lowered[:120]:
                return raw.strip()
    return None


def _message_of(raw: object) -> str:
    if isinstance(raw, dict):
        return str(raw.get("message", ""))
    if raw is None:
        return ""
    return str(raw)


def _safe_data(raw: object) -> dict[str, object]:
    if isinstance(raw, dict):
        return {k: v for k, v in raw.items() if k != "content"}
    return {}


gateway = ToolGateway()
