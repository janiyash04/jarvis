"""Inspectable, JSON-serializable models for taught routines."""

from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
from uuid import uuid4

from core import ResultStatus


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ConditionOperator(str, Enum):
    EQUALS = "equals"
    NOT_EQUALS = "not_equals"
    EXISTS = "exists"
    NOT_EXISTS = "not_exists"
    TRUTHY = "truthy"
    FALSY = "falsy"


class TriggerKind(str, Enum):
    MANUAL = "manual"
    PHRASE = "phrase"
    EVENT = "event"
    SCHEDULE = "schedule"


class RoutineRunStatus(str, Enum):
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


class SuggestionStatus(str, Enum):
    OBSERVING = "observing"
    SUGGESTED = "suggested"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


@dataclass(frozen=True)
class RoutineCondition:
    source: str
    operator: ConditionOperator
    expected: object | None = None

    def as_dict(self) -> dict[str, object]:
        return {"source": self.source, "operator": self.operator.value, "expected": self.expected}

    @classmethod
    def from_dict(cls, value: dict[str, object]) -> "RoutineCondition":
        return cls(str(value["source"]), ConditionOperator(str(value["operator"])), value.get("expected"))


@dataclass(frozen=True)
class RoutineStep:
    tool_name: str
    arguments: dict[str, object]
    step_id: str = field(default_factory=lambda: f"step_{uuid4().hex}")
    condition: RoutineCondition | None = None
    continue_on_failure: bool = False

    def as_dict(self) -> dict[str, object]:
        return {
            "step_id": self.step_id,
            "tool_name": self.tool_name,
            "arguments": self.arguments,
            "condition": self.condition.as_dict() if self.condition else None,
            "continue_on_failure": self.continue_on_failure,
        }

    @classmethod
    def from_dict(cls, value: dict[str, object]) -> "RoutineStep":
        condition = value.get("condition")
        return cls(
            tool_name=str(value["tool_name"]),
            arguments=dict(value.get("arguments") or {}),
            step_id=str(value["step_id"]),
            condition=RoutineCondition.from_dict(condition) if isinstance(condition, dict) else None,
            continue_on_failure=bool(value.get("continue_on_failure", False)),
        )


@dataclass(frozen=True)
class TriggerDefinition:
    kind: TriggerKind
    value: str
    enabled: bool = True

    def as_dict(self) -> dict[str, object]:
        return {"kind": self.kind.value, "value": self.value, "enabled": self.enabled}

    @classmethod
    def from_dict(cls, value: dict[str, object]) -> "TriggerDefinition":
        return cls(TriggerKind(str(value["kind"])), str(value.get("value", "")), bool(value.get("enabled", True)))


@dataclass(frozen=True)
class Routine:
    name: str
    description: str
    steps: tuple[RoutineStep, ...]
    triggers: tuple[TriggerDefinition, ...] = ()
    routine_id: str = field(default_factory=lambda: f"routine_{uuid4().hex}")
    enabled: bool = False
    user_approved: bool = False
    revision: int = 1
    created_at: str = field(default_factory=utc_now)
    updated_at: str = field(default_factory=utc_now)

    def as_dict(self) -> dict[str, object]:
        return {
            "routine_id": self.routine_id,
            "name": self.name,
            "description": self.description,
            "steps": [step.as_dict() for step in self.steps],
            "triggers": [trigger.as_dict() for trigger in self.triggers],
            "enabled": self.enabled,
            "user_approved": self.user_approved,
            "revision": self.revision,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, value: dict[str, object]) -> "Routine":
        return cls(
            routine_id=str(value["routine_id"]),
            name=str(value["name"]),
            description=str(value.get("description", "")),
            steps=tuple(RoutineStep.from_dict(step) for step in value.get("steps", [])),
            triggers=tuple(TriggerDefinition.from_dict(trigger) for trigger in value.get("triggers", [])),
            enabled=bool(value.get("enabled", False)),
            user_approved=bool(value.get("user_approved", False)),
            revision=int(value.get("revision", 1)),
            created_at=str(value.get("created_at") or utc_now()),
            updated_at=str(value.get("updated_at") or utc_now()),
        )

    def revised(self, *, steps: tuple[RoutineStep, ...] | None = None, triggers: tuple[TriggerDefinition, ...] | None = None) -> "Routine":
        return replace(
            self,
            steps=steps if steps is not None else self.steps,
            triggers=triggers if triggers is not None else self.triggers,
            enabled=False,
            user_approved=False,
            revision=self.revision + 1,
            updated_at=utc_now(),
        )


@dataclass(frozen=True)
class RoutineStepExecution:
    step_id: str
    tool_name: str
    status: ResultStatus
    message: str
    error_code: str | None = None

    def as_dict(self) -> dict[str, object]:
        return {
            "step_id": self.step_id,
            "tool_name": self.tool_name,
            "status": self.status.value,
            "message": self.message,
            "error_code": self.error_code,
        }


@dataclass(frozen=True)
class RoutineExecution:
    routine_id: str
    status: RoutineRunStatus
    steps: tuple[RoutineStepExecution, ...]
    started_at: str
    completed_at: str

    @property
    def message(self) -> str:
        completed = sum(step.status in {ResultStatus.SUCCESS, ResultStatus.PARTIAL} for step in self.steps)
        return f"Routine {self.status.value}: {completed}/{len(self.steps)} step(s) completed."


@dataclass(frozen=True)
class RoutineSuggestion:
    signature: str
    tool_names: tuple[str, ...]
    occurrences: int
    status: SuggestionStatus
