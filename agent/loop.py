"""The explicit, bounded model/tool loop.

This replaces the provider SDK's *automatic* function calling. That feature
is convenient and, for an assistant that touches a real machine, unsafe: the
SDK resolves a model's function call by importing and invoking the raw Python
object, in-process, with no permission gate, no timeout, no postcondition
check and no record. The model's intent became an executed side effect with
nothing in between.

Here the runtime keeps control of every step:

    model proposes  ->  runtime validates  ->  runtime authorizes
                    ->  runtime executes    ->  runtime verifies
                    ->  runtime reports a structured result back

and only then lets the model speak again. The loop is bounded, detects
repetition, refuses to retry non-idempotent side effects, and handles the
awkward real-world case (visible in this project's own logs) of a response
that contains function-call parts and no text at all.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
import json
import random
import threading
import time

from .gateway import ToolGateway, gateway as default_gateway
from .ledger import ActionState, ExecutionLedger


DEFAULT_MAX_ITERATIONS = 6
DEFAULT_MAX_REPEATS = 2
# One retry covers the common brief 503; more than that just delays telling
# the user something is wrong.
DEFAULT_PROVIDER_ATTEMPTS = 2


@dataclass(frozen=True)
class ToolCall:
    """A tool invocation proposed by the model."""

    name: str
    arguments: dict = field(default_factory=dict)
    call_id: str | None = None

    def signature(self) -> str:
        try:
            rendered = json.dumps(self.arguments, sort_keys=True, default=str)
        except Exception:
            rendered = str(sorted(self.arguments))
        return f"{self.name}:{rendered}"


@dataclass(frozen=True)
class ModelTurn:
    """One response from the model: prose, tool calls, or both."""

    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    finish_reason: str | None = None

    @property
    def wants_tools(self) -> bool:
        return bool(self.tool_calls)


@dataclass(frozen=True)
class ToolOutcome:
    """The structured result handed back to the model."""

    call: ToolCall
    state: ActionState
    message: str
    data: dict = field(default_factory=dict)
    error_code: str | None = None
    verified: bool = False

    def as_model_payload(self) -> dict[str, object]:
        """What the model is told. Deliberately explicit about verification:
        the model must not be able to mistake 'ran' for 'confirmed'."""
        return {
            "tool": self.call.name,
            "state": self.state.value,
            "verified": self.verified,
            "message": self.message[:2000],
            "data": self.data,
            "error_code": self.error_code,
        }


@dataclass
class LoopResult:
    text: str
    ledger: ExecutionLedger
    iterations: int = 0
    stopped_because: str = "model_finished"
    outcomes: list[ToolOutcome] = field(default_factory=list)
    provider_error: str = ""

    @property
    def used_tools(self) -> bool:
        return bool(self.outcomes)


class ModelClient:
    """Protocol for anything that can take a conversation and reply.

    Implementations must not execute tools themselves -- they only report
    what the model asked for.
    """

    def send(
        self,
        prompt: str,
        *,
        tool_results: Sequence[ToolOutcome] = (),
        tools: Sequence[dict] = (),
    ) -> ModelTurn:  # pragma: no cover - interface
        raise NotImplementedError


# Provider-side blips that are worth one more try: the server was briefly
# unavailable, not the request being wrong. Quota and auth failures are
# excluded deliberately -- retrying those just burns another request off a
# daily allowance that is already exhausted.
_TRANSIENT_MARKERS = (
    "503", "500", "502", "504", "unavailable", "overloaded",
    "deadline", "timed out", "timeout", "connection reset",
    "temporarily", "try again",
)

_PERMANENT_MARKERS = (
    "429", "resource_exhausted", "quota", "401", "403", "api_key",
    "permission", "not_found", "404", "invalid",
)


def is_transient_provider_error(exc: Exception) -> bool:
    """Whether a failed model call is worth retrying."""
    text = str(exc).lower()
    if any(marker in text for marker in _PERMANENT_MARKERS):
        return False
    return any(marker in text for marker in _TRANSIENT_MARKERS)


def _send_with_retry(
    client: ModelClient,
    prompt: str,
    pending: Sequence[ToolOutcome],
    declarations: Sequence[dict],
    *,
    attempts: int,
    sleeper=time.sleep,
) -> ModelTurn:
    """Call the model, retrying briefly on transient provider failures.

    This retry lives HERE rather than in the caller for a reason found in
    production: the loop catches every provider exception and converts it to
    a `provider_error` result, so an outer `except` in gemini_client could
    never see it. Two turns on 2026-09-08 died on a Gemini 503 with no retry
    at all, because the refactor that introduced this loop silently orphaned
    the retry that used to wrap the raw SDK call.

    Retrying generation is safe: it has no side effects. Tool execution is
    not retried here -- non-idempotent actions are guarded separately.
    """
    last: Exception | None = None
    for attempt in range(1, max(1, attempts) + 1):
        try:
            return client.send(prompt, tool_results=tuple(pending),
                               tools=declarations)
        except Exception as exc:
            last = exc
            if attempt >= attempts or not is_transient_provider_error(exc):
                raise
            # Exponential backoff with jitter, so a burst of turns doesn't
            # retry in lockstep against an already-struggling endpoint.
            delay = min(4.0, 0.75 * (2 ** (attempt - 1)))
            sleeper(delay + random.uniform(0, 0.4))
    raise last if last else RuntimeError("provider call failed")


def _execute(tool_gateway, call, ledger, attempt, cancel_event, grounding=()):
    """Call the gateway, passing the turn's cancel event where supported.

    ``_ReadOnlyGateway`` and test doubles may implement the narrower
    signature, so this degrades rather than requiring every collaborator to
    accept the keyword.
    """
    try:
        return tool_gateway.execute(
            call.name,
            call.arguments,
            ledger,
            attempt=attempt,
            cancel_event=cancel_event,
            grounding=grounding,
        )
    except TypeError:
        return tool_gateway.execute(
            call.name, call.arguments, ledger, attempt=attempt
        )


def run_tool_loop(
    prompt: str,
    client: ModelClient,
    *,
    tool_gateway: ToolGateway | None = None,
    ledger: ExecutionLedger | None = None,
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
    max_repeats: int = DEFAULT_MAX_REPEATS,
    cancel_event: threading.Event | None = None,
    provider_attempts: int = DEFAULT_PROVIDER_ATTEMPTS,
    sleeper=time.sleep,
) -> LoopResult:
    """Drive the model to a final answer, executing tools under our control."""
    tool_gateway = tool_gateway if tool_gateway is not None else default_gateway
    # NB: an empty ExecutionLedger is falsy (it defines __len__), so this must
    # be an identity check -- `ledger or ExecutionLedger()` silently discards
    # the caller's ledger and loses the whole turn's execution record.
    ledger = ledger if ledger is not None else ExecutionLedger()
    declarations = tool_gateway.declarations()

    result = LoopResult(text="", ledger=ledger)
    pending: list[ToolOutcome] = []
    seen_signatures: dict[str, int] = {}
    executed_side_effects: set[str] = set()

    for iteration in range(1, max_iterations + 1):
        result.iterations = iteration

        if cancel_event is not None and cancel_event.is_set():
            result.stopped_because = "cancelled"
            result.text = result.text or "Stopped."
            return result

        try:
            turn = _send_with_retry(
                client, prompt, pending, declarations,
                attempts=provider_attempts, sleeper=sleeper,
            )
        except Exception as exc:
            result.stopped_because = f"provider_error:{type(exc).__name__}"
            result.provider_error = str(exc)
            result.text = ""
            return result

        pending = []

        if not turn.wants_tools:
            # Normal completion. Note that text may legitimately be empty if
            # the model emitted only function-call parts and we filtered an
            # invalid one out; the caller renders from the ledger in that case.
            result.text = turn.text or ""
            result.stopped_because = "model_finished"
            return result

        for call in turn.tool_calls:
            signature = call.signature()
            seen = seen_signatures.get(signature, 0)
            seen_signatures[signature] = seen + 1

            if seen >= max_repeats:
                outcome = ToolOutcome(
                    call=call,
                    state=ActionState.FAILED,
                    message=(
                        f"Refused: {call.name} was already attempted "
                        f"{seen} times with identical arguments this turn."
                    ),
                    error_code="REPEATED_CALL",
                )
                pending.append(outcome)
                result.outcomes.append(outcome)
                continue

            # Never re-run a non-idempotent side effect. Retrying "send email"
            # because the model asked twice is how duplicates get sent.
            from . import catalog
            spec = catalog.get(call.name)
            if (
                spec is not None
                and not spec.idempotent
                and spec.side_effect.requires_verification
                and signature in executed_side_effects
            ):
                outcome = ToolOutcome(
                    call=call,
                    state=ActionState.FAILED,
                    message=(
                        f"Refused: {call.name} is not safe to repeat and has "
                        "already run this turn."
                    ),
                    error_code="NON_IDEMPOTENT_REPEAT",
                )
                pending.append(outcome)
                result.outcomes.append(outcome)
                continue

            record = _execute(
                tool_gateway, call, ledger, seen + 1, cancel_event,
                grounding=(prompt,),
            )

            if spec is not None and spec.side_effect.requires_verification:
                if record.attempted:
                    executed_side_effects.add(signature)

            outcome = ToolOutcome(
                call=call,
                state=record.state,
                message=record.message or "",
                data=record.data,
                error_code=record.error_code,
                verified=record.state is ActionState.VERIFIED,
            )
            pending.append(outcome)
            result.outcomes.append(outcome)

            if cancel_event is not None and cancel_event.is_set():
                result.stopped_because = "cancelled"
                result.text = ""
                return result

    result.stopped_because = "max_iterations"
    result.text = ""
    return result
