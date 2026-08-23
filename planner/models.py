"""Typed execution-plan and task result models."""

from dataclasses import dataclass, field, replace
from enum import Enum

from core.ids import new_plan_id, new_task_id
from core.result import ResultStatus

from .intent_router import RoutedIntent


class PlanStatus(str, Enum):
    CREATED = "created"
    RUNNING = "running"
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class PlannedTask:
    intent: RoutedIntent
    task_id: str = field(default_factory=new_task_id)
    dependencies: tuple[str, ...] = ()
    continue_on_failure: bool = True
    parallel_safe: bool = False
    retry_limit: int = 0


@dataclass(frozen=True)
class ExecutionPlan:
    original_request: str
    tasks: tuple[PlannedTask, ...]
    plan_id: str = field(default_factory=new_plan_id)
    status: PlanStatus = PlanStatus.CREATED

    def replace_task(self, task_id: str, replacement: PlannedTask) -> "ExecutionPlan":
        if self.status is not PlanStatus.CREATED:
            raise ValueError("Only a pending plan can be modified")
        found = False
        updated = []
        for task in self.tasks:
            if task.task_id == task_id:
                updated.append(replace(replacement, task_id=task_id))
                found = True
            else:
                updated.append(task)
        if not found:
            raise KeyError(task_id)
        return replace(self, tasks=tuple(updated))


@dataclass(frozen=True)
class TaskExecution:
    task_id: str
    status: ResultStatus
    message: str
    attempts: int = 1
    error: str | None = None


@dataclass(frozen=True)
class PlanExecution:
    plan_id: str
    status: PlanStatus
    tasks: tuple[TaskExecution, ...]

    @property
    def message(self) -> str:
        messages = [task.message for task in self.tasks if task.message]
        if not messages:
            return "No plan actions were completed."
        prefix = "Partially completed: " if self.status is PlanStatus.PARTIAL else ""
        return prefix + " ".join(messages)
