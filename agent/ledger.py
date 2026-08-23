"""Typed action states and the per-turn execution ledger.

The ledger is the single authoritative record of what JARVIS actually did
during one request. The response renderer reconciles the model's words
against it (see ``agent.truthfulness``), so a claim that isn't backed by a
record here cannot survive into spoken output.

Two distinctions matter and are deliberately kept separate, because
collapsing them is the root cause of false success claims:

1. **Executed** -- the tool ran and returned without raising.
2. **Verified** -- a postcondition check independently observed the intended
   effect (the window really is open, the file really contains the text).

``SUCCEEDED_UNVERIFIED`` is the honest state for "we ran it, we believe it
worked, nothing confirmed it." It must never be reported as plain success
for a side-effecting tool.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
import threading

from core.ids import new_task_id


class ActionState(str, Enum):
    """The normalized outcome of one attempted tool execution."""

    NOT_STARTED = "not_started"
    STARTED = "started"
    SUCCEEDED_UNVERIFIED = "succeeded_unverified"
    VERIFIED = "verified"
    PARTIAL = "partial"
    FAILED = "failed"
    DENIED = "denied"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"
    UNKNOWN = "unknown"

    @property
    def is_terminal(self) -> bool:
        return self not in {ActionState.NOT_STARTED, ActionState.STARTED}

    @property
    def is_unsuccessful(self) -> bool:
        """States that must never be described as the action having happened."""
        return self in {
            ActionState.NOT_STARTED,
            ActionState.FAILED,
            ActionState.DENIED,
            ActionState.CANCELLED,
            ActionState.TIMED_OUT,
            ActionState.UNKNOWN,
        }


class SideEffect(str, Enum):
    """What executing a tool changes outside JARVIS's own process.

    This drives how strictly a completion claim is policed. Reading the
    clock changes nothing, so "I checked the time" needs no verification.
    Sending an email changes the outside world irreversibly, so "I sent it"
    demands proof.
    """

    NONE = "none"                # pure read / internal computation
    INTERNAL_STATE = "internal"  # JARVIS's own memory, settings, UI mode
    LOCAL_SYSTEM = "local"       # the user's machine: apps, files, clipboard
    EXTERNAL = "external"        # network/3rd-party: email, calendar, web posts
    DESTRUCTIVE = "destructive"  # deletion, shutdown, overwrite

    @property
    def requires_verification(self) -> bool:
        """Whether a completion claim needs independent confirmation."""
        return self in {
            SideEffect.LOCAL_SYSTEM,
            SideEffect.EXTERNAL,
            SideEffect.DESTRUCTIVE,
        }


class SuccessContract(str, Enum):
    """How a tool is permitted to establish that it succeeded."""

    # The tool's own return value is authoritative. Only legitimate for
    # deterministic/internal work with no external postcondition to observe.
    RETURN_VALUE = "return_value"
    # A postcondition check must independently confirm the effect before the
    # action may be described as done.
    VERIFICATION_REQUIRED = "verification_required"


@dataclass(frozen=True)
class ExecutionRecord:
    """One attempted tool execution, with everything needed to judge a claim."""

    turn_id: str
    execution_id: str
    tool_name: str
    arguments: dict[str, object] = field(default_factory=dict)
    state: ActionState = ActionState.NOT_STARTED
    side_effect: SideEffect = SideEffect.NONE
    success_contract: SuccessContract = SuccessContract.VERIFICATION_REQUIRED
    permission: str = "safe"
    permission_allowed: bool = True
    permission_reason: str = ""
    message: str = ""
    data: dict[str, object] = field(default_factory=dict)
    error_code: str | None = None
    error_details: str | None = None
    verification_strategy: str = "none"
    verification_performed: bool = False
    verification_passed: bool = False
    verification_evidence: dict[str, object] = field(default_factory=dict)
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    completed_at: datetime | None = None
    duration_ms: float = 0.0
    idempotent: bool = False
    attempt: int = 1

    @property
    def proves_completion(self) -> bool:
        """Whether this record licenses saying the action was done.

        A side-effecting tool needs VERIFIED. A tool with no external
        postcondition may rely on its own return value, but only when it
        explicitly declares that contract.
        """
        if self.state is ActionState.VERIFIED:
            return True
        if self.state is not ActionState.SUCCEEDED_UNVERIFIED:
            return False
        if self.success_contract is SuccessContract.RETURN_VALUE:
            return not self.side_effect.requires_verification
        return False

    @property
    def attempted(self) -> bool:
        """Whether execution actually began (vs. denied/never started)."""
        return self.state not in {
            ActionState.NOT_STARTED,
            ActionState.DENIED,
        }

    def as_dict(self) -> dict[str, object]:
        return {
            "turn_id": self.turn_id,
            "execution_id": self.execution_id,
            "tool_name": self.tool_name,
            "arguments": self.arguments,
            "state": self.state.value,
            "side_effect": self.side_effect.value,
            "success_contract": self.success_contract.value,
            "permission": self.permission,
            "permission_allowed": self.permission_allowed,
            "permission_reason": self.permission_reason,
            "message": self.message,
            "data": self.data,
            "error_code": self.error_code,
            "error_details": self.error_details,
            "verification_strategy": self.verification_strategy,
            "verification_performed": self.verification_performed,
            "verification_passed": self.verification_passed,
            "verification_evidence": self.verification_evidence,
            "started_at": self.started_at.isoformat(),
            "completed_at": self.completed_at.isoformat() if self.completed_at else None,
            "duration_ms": round(self.duration_ms, 3),
            "idempotent": self.idempotent,
            "attempt": self.attempt,
        }


class ExecutionLedger:
    """Thread-safe, append-only record of one turn's executions."""

    def __init__(self, turn_id: str | None = None) -> None:
        self.turn_id = turn_id or new_task_id()
        self._records: list[ExecutionRecord] = []
        self._lock = threading.RLock()

    def __len__(self) -> int:
        with self._lock:
            return len(self._records)

    def __iter__(self) -> Iterator[ExecutionRecord]:
        return iter(self.records())

    def records(self) -> tuple[ExecutionRecord, ...]:
        with self._lock:
            return tuple(self._records)

    def start(
        self,
        tool_name: str,
        arguments: dict[str, object] | None = None,
        *,
        side_effect: SideEffect = SideEffect.NONE,
        success_contract: SuccessContract = SuccessContract.VERIFICATION_REQUIRED,
        permission: str = "safe",
        idempotent: bool = False,
        attempt: int = 1,
    ) -> ExecutionRecord:
        record = ExecutionRecord(
            turn_id=self.turn_id,
            execution_id=new_task_id(),
            tool_name=tool_name,
            arguments=dict(arguments or {}),
            state=ActionState.STARTED,
            side_effect=side_effect,
            success_contract=success_contract,
            permission=permission,
            idempotent=idempotent,
            attempt=attempt,
        )
        with self._lock:
            self._records.append(record)
        return record

    def finish(self, record: ExecutionRecord, **updates: object) -> ExecutionRecord:
        """Replace a record in place with its terminal form."""
        completed = updates.pop("completed_at", None) or datetime.now(timezone.utc)
        duration = updates.pop("duration_ms", None)
        if duration is None:
            duration = (completed - record.started_at).total_seconds() * 1000.0
        updated = replace(
            record,
            completed_at=completed,
            duration_ms=float(duration),
            **updates,
        )
        with self._lock:
            for index, existing in enumerate(self._records):
                if existing.execution_id == record.execution_id:
                    self._records[index] = updated
                    break
            else:
                self._records.append(updated)
        return updated

    # -- queries used by the response renderer ---------------------------

    def side_effecting(self) -> tuple[ExecutionRecord, ...]:
        return tuple(
            record for record in self.records()
            if record.side_effect is not SideEffect.NONE
        )

    def completed_actions(self) -> tuple[ExecutionRecord, ...]:
        return tuple(record for record in self.records() if record.proves_completion)

    def unsuccessful_actions(self) -> tuple[ExecutionRecord, ...]:
        return tuple(
            record for record in self.records() if record.state.is_unsuccessful
        )

    def unverified_actions(self) -> tuple[ExecutionRecord, ...]:
        """Ran and did not raise, but nothing confirmed the effect."""
        return tuple(
            record for record in self.records()
            if record.state is ActionState.SUCCEEDED_UNVERIFIED
            and not record.proves_completion
        )

    def has_any_action(self) -> bool:
        return bool(self.side_effecting())

    def summary(self) -> dict[str, object]:
        records = self.records()
        counts: dict[str, int] = {}
        for record in records:
            counts[record.state.value] = counts.get(record.state.value, 0) + 1
        return {
            "turn_id": self.turn_id,
            "executions": len(records),
            "states": counts,
            "completed": [r.tool_name for r in self.completed_actions()],
            "unverified": [r.tool_name for r in self.unverified_actions()],
            "unsuccessful": [r.tool_name for r in self.unsuccessful_actions()],
        }

    def as_dicts(self) -> list[dict[str, object]]:
        return [record.as_dict() for record in self.records()]


def merge(ledgers: Iterable[ExecutionLedger]) -> ExecutionLedger:
    """Combine sub-ledgers (e.g. per plan step) into one turn ledger."""
    combined = ExecutionLedger()
    for ledger in ledgers:
        for record in ledger.records():
            with combined._lock:  # noqa: SLF001 - same module, intentional
                combined._records.append(replace(record, turn_id=combined.turn_id))
    return combined
