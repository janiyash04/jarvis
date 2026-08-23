import threading
import unittest

from core.result import ResultStatus
from planner import (
    ExecutionPlan,
    IntentKind,
    PlanCancellation,
    PlanExecutor,
    PlanStatus,
    PlannedTask,
    RoutedIntent,
    TaskQueue,
    decompose_compound,
)


def task(kind, transcript, **options):
    return PlannedTask(RoutedIntent(kind, transcript, 1.0), **options)


class DecomposerTests(unittest.TestCase):
    def test_required_dashboard_and_camera_command_creates_two_tasks(self):
        plan = decompose_compound("Open the dashboard and open the camera")
        self.assertIsNotNone(plan)
        self.assertEqual(
            [item.intent.kind for item in plan.tasks],
            [IntentKind.DASHBOARD_SHOW, IntentKind.CAMERA_OPEN],
        )

    def test_then_creates_dependency_but_and_does_not(self):
        sequential = decompose_compound("open notepad then open example.com")
        self.assertEqual(
            sequential.tasks[1].dependencies,
            (sequential.tasks[0].task_id,),
        )
        independent = decompose_compound("open notepad and open example.com")
        self.assertEqual(independent.tasks[1].dependencies, ())


class PlanExecutorTests(unittest.TestCase):
    def test_both_compound_actions_are_attempted(self):
        plan = decompose_compound("Open the dashboard and open the camera")
        called = []
        result = PlanExecutor(
            lambda item: called.append(item.intent.kind) or f"{item.intent.kind.value} done."
        ).execute(plan)
        self.assertEqual(result.status, PlanStatus.SUCCESS)
        self.assertEqual(len(called), 2)

    def test_failure_does_not_stop_independent_task_and_reports_partial(self):
        first = task(IntentKind.CAMERA_OPEN, "camera")
        second = task(IntentKind.DATETIME, "calendar")
        plan = ExecutionPlan("camera and calendar", (first, second))
        called = []

        def handler(item):
            called.append(item.task_id)
            if item.task_id == first.task_id:
                raise RuntimeError("camera busy")
            return "Calendar opened."

        result = PlanExecutor(handler).execute(plan)
        self.assertEqual(called, [first.task_id, second.task_id])
        self.assertEqual(result.status, PlanStatus.PARTIAL)
        self.assertEqual(result.tasks[0].status, ResultStatus.FAILED)
        self.assertEqual(result.tasks[1].status, ResultStatus.SUCCESS)

    def test_retry_and_cancellation(self):
        attempts = []
        retry_task = task(IntentKind.DATETIME, "time", retry_limit=1)

        def flaky(item):
            attempts.append(item.task_id)
            if len(attempts) == 1:
                raise RuntimeError("temporary")
            return "done"

        result = PlanExecutor(flaky).execute(ExecutionPlan("time", (retry_task,)))
        self.assertEqual(result.tasks[0].attempts, 2)
        cancellation = PlanCancellation()
        cancellation.cancel()
        cancelled = PlanExecutor(flaky).execute(
            ExecutionPlan("time", (retry_task,)), cancellation=cancellation
        )
        self.assertEqual(cancelled.status, PlanStatus.CANCELLED)

    def test_parallel_safe_tasks_overlap(self):
        second_started = threading.Event()
        first_observed_second = []
        first = task(IntentKind.DATETIME, "one", parallel_safe=True)
        second = task(IntentKind.DATETIME, "two", parallel_safe=True)

        def handler(item):
            if item.task_id == first.task_id:
                first_observed_second.append(second_started.wait(timeout=0.5))
            else:
                second_started.set()
            return "done"

        result = PlanExecutor(handler).execute(ExecutionPlan("both", (first, second)))
        self.assertEqual(result.status, PlanStatus.SUCCESS)
        self.assertEqual(first_observed_second, [True])


class TaskQueueTests(unittest.TestCase):
    def test_pending_plan_can_be_modified_and_cancelled(self):
        original = task(IntentKind.APP_OPEN, "open notepad")
        replacement = task(IntentKind.APP_OPEN, "open calc")
        plan = ExecutionPlan("open app", (original,))
        queue = TaskQueue()
        queue.enqueue(plan)
        self.assertTrue(queue.modify(plan.plan_id, original.task_id, replacement))
        self.assertEqual(
            queue.snapshot()[0].tasks[0].intent.original_transcript,
            "open calc",
        )
        self.assertTrue(queue.cancel(plan.plan_id))
        self.assertIsNone(queue.dequeue())


if __name__ == "__main__":
    unittest.main()
