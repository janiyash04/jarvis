"""Thread-safe pending-plan queue with cancellation and modification."""

from collections import deque
import threading

from .models import ExecutionPlan, PlannedTask


class TaskQueue:
    def __init__(self) -> None:
        self._plans: deque[ExecutionPlan] = deque()
        self._cancelled: set[str] = set()
        self._lock = threading.RLock()

    def enqueue(self, plan: ExecutionPlan) -> None:
        with self._lock:
            self._plans.append(plan)

    def dequeue(self) -> ExecutionPlan | None:
        with self._lock:
            while self._plans:
                plan = self._plans.popleft()
                if plan.plan_id not in self._cancelled:
                    return plan
            return None

    def cancel(self, plan_id: str) -> bool:
        with self._lock:
            exists = any(plan.plan_id == plan_id for plan in self._plans)
            self._cancelled.add(plan_id)
            return exists

    def is_cancelled(self, plan_id: str) -> bool:
        with self._lock:
            return plan_id in self._cancelled

    def modify(
        self,
        plan_id: str,
        task_id: str,
        replacement: PlannedTask,
    ) -> bool:
        with self._lock:
            plans = list(self._plans)
            for index, plan in enumerate(plans):
                if plan.plan_id == plan_id:
                    plans[index] = plan.replace_task(task_id, replacement)
                    self._plans = deque(plans)
                    return True
        return False

    def snapshot(self) -> tuple[ExecutionPlan, ...]:
        with self._lock:
            return tuple(self._plans)
