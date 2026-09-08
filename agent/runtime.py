"""The one request pipeline. Voice and typed input both enter here.

    normalize -> transcript confidence -> risk classification -> context
    -> model/tool loop -> verification (in the gateway) -> truthfulness
    -> memory + logging

Before this existed, ``main.py`` had two nearly-identical code paths that
each ended in ``provider_router.generate(AIRequest(text)).text`` and spoke
whatever came back. Fixing a grounding bug meant fixing it twice, and the
model's final sentence reached the speakers unchecked.

Everything here is dependency-injected so the whole pipeline is testable
without Gemini, Ollama, a microphone or a desktop.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import threading

from .gateway import ToolGateway, gateway as default_gateway
from .ledger import ExecutionLedger
from .loop import LoopResult, ModelClient, run_tool_loop
from .transcript import TranscriptAssessment, TranscriptConfidence, assess
from .truthfulness import GuardDecision, enforce, render_action_summary


@dataclass
class TurnTrace:
    """Privacy-safe record of how one request was handled."""

    turn_id: str
    source: str = "voice"
    transcript_confidence: str = "ok"
    transcript_reason: str = ""
    acted: bool = False
    iterations: int = 0
    stopped_because: str = ""
    executions: list[dict] = field(default_factory=list)
    guard_modified: bool = False
    guard_notes: list[str] = field(default_factory=list)
    retrieval: dict = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "turn_id": self.turn_id,
            "source": self.source,
            "transcript_confidence": self.transcript_confidence,
            "transcript_reason": self.transcript_reason,
            "acted": self.acted,
            "iterations": self.iterations,
            "stopped_because": self.stopped_because,
            "executions": self.executions,
            "guard_modified": self.guard_modified,
            "guard_notes": self.guard_notes,
            "retrieval": self.retrieval,
        }


@dataclass
class TurnResult:
    text: str
    ledger: ExecutionLedger
    trace: TurnTrace
    guard: GuardDecision | None = None
    loop: LoopResult | None = None

    @property
    def modified_by_guard(self) -> bool:
        return bool(self.guard and self.guard.modified)

    @property
    def provider_failed(self) -> bool:
        """The model itself could not be reached or refused the request.

        Distinct from a tool failing or the loop hitting its ceiling: nothing
        was generated at all. Callers that own a fallback (a cheaper model,
        a local one) need to see this rather than a polite apology string.
        """
        return bool(self.loop and self.loop.stopped_because.startswith("provider_error"))

    @property
    def provider_error(self) -> str:
        return self.loop.provider_error if self.loop else ""


ConversationLogger = Callable[[str, str], None]


def _noop_logger(role: str, text: str) -> None:  # pragma: no cover - trivial
    return None


def handle_request(
    text: str,
    client: ModelClient,
    *,
    source: str = "voice",
    tool_gateway: ToolGateway | None = None,
    conversation_logger: ConversationLogger | None = None,
    cancel_event: threading.Event | None = None,
    max_iterations: int = 6,
    allow_actions: bool = True,
    trace_sink: Callable[[TurnTrace], None] | None = None,
) -> TurnResult:
    """Run one request end to end and return grounded, guarded output."""
    tool_gateway = tool_gateway or default_gateway
    logger = conversation_logger or _noop_logger
    ledger = ExecutionLedger()
    trace = TurnTrace(turn_id=ledger.turn_id, source=source)

    assessment: TranscriptAssessment = assess(text)
    trace.transcript_confidence = assessment.confidence.value
    trace.transcript_reason = assessment.reason

    if assessment.confidence is TranscriptConfidence.EMPTY:
        reply = assessment.clarification()
        trace.stopped_because = "empty_transcript"
        _emit(trace_sink, trace)
        return TurnResult(reply, ledger, trace)

    # A transcript that doesn't read like a request never drives an action.
    # This is the deterministic half of the fix for acting on mishears; the
    # prompt rule is the advisory half.
    if assessment.confidence is TranscriptConfidence.LOW:
        reply = assessment.clarification()
        trace.stopped_because = "low_confidence_transcript"
        logger("user", text)
        logger("model", reply)
        _emit(trace_sink, trace)
        return TurnResult(reply, ledger, trace)

    effective_gateway = tool_gateway if allow_actions else _ReadOnlyGateway(tool_gateway)

    loop_result = run_tool_loop(
        assessment.text,
        client,
        tool_gateway=effective_gateway,
        ledger=ledger,
        max_iterations=max_iterations,
        cancel_event=cancel_event,
    )

    trace.iterations = loop_result.iterations
    trace.stopped_because = loop_result.stopped_because
    trace.acted = ledger.has_any_action()
    trace.executions = ledger.as_dicts()

    reply = (loop_result.text or "").strip()

    # A response with only function-call parts, an exhausted loop, or a
    # provider error can all leave us with no prose. Rather than inventing a
    # sentence, describe exactly what the ledger says happened.
    if not reply:
        reply = render_action_summary(ledger)
    if not reply:
        reply = _fallback_message(loop_result.stopped_because)

    guard = enforce(reply, ledger)
    trace.guard_modified = guard.modified
    trace.guard_notes = list(guard.notes)

    logger("user", text)
    logger("model", guard.text)
    _emit(trace_sink, trace)

    return TurnResult(guard.text, ledger, trace, guard=guard, loop=loop_result)


def _fallback_message(stopped_because: str) -> str:
    if stopped_because == "cancelled":
        return "Stopped."
    if stopped_because == "max_iterations":
        return (
            "I wasn't able to finish that — I kept going in circles, "
            "so I stopped rather than guess."
        )
    if stopped_because.startswith("provider_error"):
        return "I couldn't reach my language model just then."
    return "I'm not sure how to respond to that."


def _emit(sink, trace: TurnTrace) -> None:
    if sink is None:
        return
    try:
        sink(trace)
    except Exception:
        # Observability must never break a turn.
        pass


class _ReadOnlyGateway:
    """Wraps a gateway and denies anything with an external side effect.

    Used when the caller has decided actions are not permitted for this turn
    (for example a conversational fallback on a text-only local model, which
    has no tools and must not be allowed to imply it performed any).
    """

    def __init__(self, inner: ToolGateway) -> None:
        self._inner = inner

    def declarations(self):
        from . import catalog
        return [
            self._inner.declaration(spec)
            for spec in catalog.all_specs()
            if not spec.side_effect.requires_verification
        ]

    def execute(self, tool_name, arguments, ledger, *, attempt: int = 1):
        from . import catalog
        from .ledger import ActionState

        spec = catalog.get(tool_name)
        if spec is not None and spec.side_effect.requires_verification:
            record = ledger.start(
                spec.name,
                dict(arguments or {}),
                side_effect=spec.side_effect,
                success_contract=spec.success_contract,
                permission=spec.permission,
            )
            return ledger.finish(
                record,
                state=ActionState.DENIED,
                message="Actions are disabled for this turn.",
                error_code="ACTIONS_DISABLED",
                permission_allowed=False,
                permission_reason="read-only turn",
            )
        return self._inner.execute(tool_name, arguments, ledger, attempt=attempt)
