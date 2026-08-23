"""Dependency-aware plan executor with retries and partial completion."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
import threading

from core.result import ResultStatus

from .models import (
    ExecutionPlan,
    PlanExecution,
    PlanStatus,
    PlannedTask,
    TaskExecution,
)


TaskHandler = Callable[[PlannedTask], object]


class PlanCancellation:
    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()


class PlanExecutor:
    def __init__(self, handler: TaskHandler) -> None:
        self._handler = handler

    def execute(
        self,
        plan: ExecutionPlan,
        *,
        cancellation: PlanCancellation | None = None,
    ) -> PlanExecution:
        cancellation = cancellation or PlanCancellation()
        pending = {task.task_id: task for task in plan.tasks}
        completed: dict[str, TaskExecution] = {}

        while pending and not cancellation.cancelled:
            ready = [
                task
                for task in pending.values()
                if all(dependency in completed for dependency in task.dependencies)
            ]
            if not ready:
                for task in pending.values():
                    completed[task.task_id] = TaskExecution(
                        task.task_id,
                        ResultStatus.FAILED,
                        "Task dependencies could not be satisfied.",
                        error="DEPENDENCY_CYCLE",
                    )
                pending.clear()
                break

            runnable: list[PlannedTask] = []
            for task in ready:
                failed_dependency = any(
                    completed[item].status not in {ResultStatus.SUCCESS, ResultStatus.PARTIAL}
                    for item in task.dependencies
                )
                if failed_dependency and not task.continue_on_failure:
                    completed[task.task_id] = TaskExecution(
                        task.task_id,
                        ResultStatus.SKIPPED,
                        "Skipped because a dependency failed.",
                    )
                    pending.pop(task.task_id)
                else:
                    runnable.append(task)

            parallel = [task for task in runnable if task.parallel_safe]
            serial = [task for task in runnable if not task.parallel_safe]
            if len(parallel) > 1:
                with ThreadPoolExecutor(max_workers=len(parallel)) as pool:
                    futures = {pool.submit(self._run_task, task): task for task in parallel}
                    for future, task in ((future, task) for future, task in futures.items()):
                        completed[task.task_id] = future.result()
                        pending.pop(task.task_id)
            else:
                serial = parallel + serial

            for task in serial:
                if cancellation.cancelled:
                    break
                completed[task.task_id] = self._run_task(task)
                pending.pop(task.task_id)

        if cancellation.cancelled:
            for task in pending.values():
                completed[task.task_id] = TaskExecution(
                    task.task_id,
                    ResultStatus.CANCELLED,
                    "Cancelled before execution.",
                )

        ordered = tuple(completed[task.task_id] for task in plan.tasks)
        status = self._status(ordered)
        return PlanExecution(plan.plan_id, status, ordered)

    def _run_task(self, task: PlannedTask) -> TaskExecution:
        last_error = None
        for attempt in range(1, task.retry_limit + 2):
            try:
                raw = self._handler(task)
                if isinstance(raw, TaskExecution):
                    return raw
                return TaskExecution(
                    task.task_id,
                    ResultStatus.SUCCESS,
                    str(raw),
                    attempts=attempt,
                )
            except Exception as exc:
                last_error = str(exc)
        return TaskExecution(
            task.task_id,
            ResultStatus.FAILED,
            "Task failed.",
            attempts=task.retry_limit + 1,
            error=last_error,
        )

    @staticmethod
    def _status(tasks: tuple[TaskExecution, ...]) -> PlanStatus:
        statuses = {task.status for task in tasks}
        if statuses == {ResultStatus.SUCCESS}:
            return PlanStatus.SUCCESS
        if ResultStatus.CANCELLED in statuses:
            return PlanStatus.CANCELLED
        if ResultStatus.SUCCESS in statuses or ResultStatus.PARTIAL in statuses:
            return PlanStatus.PARTIAL
        return PlanStatus.FAILED
