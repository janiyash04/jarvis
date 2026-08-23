from pathlib import Path
import tempfile
import threading
import time
import unittest

from automation import (
    AutomationCancellation,
    AutomationManager,
    AutomationStore,
    ConditionOperator,
    RoutineCondition,
    RoutineRunStatus,
    RoutineStep,
    TriggerDefinition,
    TriggerKind,
)
from core import Result, ResultStatus
from security import ConfirmationManager, PermissionEngine
from tools import PermissionLevel, ToolMetadata, ToolRegistry, VerificationStrategy


def schema(**properties: str) -> dict[str, object]:
    return {
        "type": "object",
        "properties": {name: {"type": value} for name, value in properties.items()},
        "required": list(properties),
    }


OUTPUT = {"type": "object", "required": ["status", "message"]}


class AutomationTeachModeTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "automation.db"
        self.calls: list[tuple[str, object]] = []
        self.registry = ToolRegistry(permission_authorizer=lambda *args: True)
        self.registry.register(
            ToolMetadata(
                "test.echo", "Echo a value", schema(value="string"), OUTPUT,
                verification_strategy=VerificationStrategy.NOT_APPLICABLE,
            ),
            lambda value: self._record("echo", value),
        )
        self.registry.register(
            ToolMetadata(
                "test.second", "Second action", schema(value="string"), OUTPUT,
                verification_strategy=VerificationStrategy.NOT_APPLICABLE,
            ),
            lambda value: self._record("second", value),
        )
        self.registry.register(
            ToolMetadata(
                "test.fail", "Always fails", schema(), OUTPUT,
                verification_strategy=VerificationStrategy.NOT_APPLICABLE,
            ),
            lambda: Result.failed("failed", error_code="TEST_FAILURE"),
        )
        self.store = AutomationStore(self.db_path)
        self.manager = AutomationManager(self.registry, self.store)

    def tearDown(self):
        self.manager.close()
        self.temp_dir.cleanup()

    def _record(self, name: str, value: object) -> Result:
        self.calls.append((name, value))
        return Result.success(f"{name}:{value}")

    def create(self, steps, *, triggers=()):
        return self.manager.create_routine(
            "Morning", "Test routine", tuple(steps), triggers=tuple(triggers), confirmed=True
        )

    def test_taught_routine_is_inspectable_safe_and_repeatable(self):
        routine = self.create([
            RoutineStep("test.echo", {"value": "one"}),
            RoutineStep("test.second", {"value": "two"}),
        ])

        first = self.manager.run(routine.routine_id)
        second = self.manager.run("Morning")
        inspected = self.manager.inspect(routine.routine_id)

        self.assertEqual(first.status, RoutineRunStatus.SUCCESS)
        self.assertEqual(second.status, RoutineRunStatus.SUCCESS)
        self.assertEqual(self.calls, [
            ("echo", "one"), ("second", "two"),
            ("echo", "one"), ("second", "two"),
        ])
        self.assertEqual(inspected.steps[0].tool_name, "test.echo")
        self.assertEqual(inspected.steps[0].arguments, {"value": "one"})

    def test_routine_and_approval_survive_store_restart(self):
        routine = self.create([RoutineStep("test.echo", {"value": "persisted"})])
        self.manager.close()
        self.store = AutomationStore(self.db_path)
        self.manager = AutomationManager(self.registry, self.store)

        restored = self.manager.inspect(routine.routine_id)

        self.assertTrue(restored.enabled)
        self.assertTrue(restored.user_approved)
        self.assertEqual(self.manager.run(restored.routine_id).status, RoutineRunStatus.SUCCESS)

    def test_saving_without_explicit_approval_is_blocked(self):
        with self.assertRaises(PermissionError):
            self.manager.create_routine(
                "Unsafe", "", (RoutineStep("test.echo", {"value": "x"}),), confirmed=False
            )
        self.assertEqual(self.manager.list(), ())

    def test_recorder_captures_only_verified_successful_actions(self):
        self.manager.recorder.start("Recorded", "verified actions")
        successful = self.registry.execute("test.echo", value="captured")
        step = self.manager.recorder.capture_execution(
            "test.echo", {"value": "captured"}, successful
        )
        failed = self.registry.execute("test.fail")
        with self.assertRaises(ValueError):
            self.manager.recorder.capture_execution("test.fail", {}, failed)
        routine = self.manager.recorder.finish(confirmed=True)

        self.assertEqual(step.tool_name, "test.echo")
        self.assertEqual(len(routine.steps), 1)
        self.assertTrue(routine.user_approved)

    def test_cancelled_recording_saves_nothing(self):
        self.manager.recorder.start("Discarded")
        result = self.registry.execute("test.echo", value="x")
        self.manager.recorder.capture_execution("test.echo", {"value": "x"}, result)

        saved = self.manager.recorder.finish(confirmed=False)

        self.assertIsNone(saved)
        self.assertEqual(self.manager.list(), ())

    def test_edit_disables_until_reapproved_and_increments_revision(self):
        routine = self.create([RoutineStep("test.echo", {"value": "old"})])

        edited = self.manager.edit_step(
            routine.routine_id, 0, arguments={"value": "new"}
        )

        self.assertFalse(edited.enabled)
        self.assertFalse(edited.user_approved)
        self.assertEqual(edited.revision, 2)
        with self.assertRaises(PermissionError):
            self.manager.run(edited.routine_id)
        approved = self.manager.approve(edited.routine_id)
        self.assertEqual(self.manager.run(approved.routine_id).status, RoutineRunStatus.SUCCESS)
        self.assertEqual(self.calls[-1], ("echo", "new"))

    def test_declarative_condition_skips_step_without_code_execution(self):
        condition = RoutineCondition(
            "variables.mode", ConditionOperator.EQUALS, "work"
        )
        routine = self.create([
            RoutineStep("test.echo", {"value": "conditional"}, condition=condition),
            RoutineStep("test.second", {"value": "always"}),
        ])

        execution = self.manager.run(routine.routine_id, variables={"mode": "home"})

        self.assertEqual(execution.steps[0].status, ResultStatus.SKIPPED)
        self.assertEqual(self.calls, [("second", "always")])

    def test_variables_are_substituted_without_evaluating_expressions(self):
        routine = self.create([
            RoutineStep("test.echo", {"value": "Hello ${person}"}),
            RoutineStep("test.second", {"value": "${raw}"}),
        ])

        execution = self.manager.run(
            routine.routine_id, variables={"person": "Ada", "raw": "literal"}
        )

        self.assertEqual(execution.status, RoutineRunStatus.SUCCESS)
        self.assertEqual(self.calls, [("echo", "Hello Ada"), ("second", "literal")])

    def test_failure_policy_stops_or_continues_deterministically(self):
        stopped = self.create([
            RoutineStep("test.fail", {}),
            RoutineStep("test.echo", {"value": "never"}),
        ])
        self.assertEqual(self.manager.run(stopped.routine_id).status, RoutineRunStatus.FAILED)
        self.assertEqual(self.calls, [])

        self.manager.disable(stopped.routine_id)
        continued = self.manager.create_routine(
            "Continue", "", (
                RoutineStep("test.fail", {}, continue_on_failure=True),
                RoutineStep("test.echo", {"value": "continued"}),
            ), confirmed=True,
        )
        execution = self.manager.run(continued.routine_id)

        self.assertEqual(execution.status, RoutineRunStatus.PARTIAL)
        self.assertEqual(self.calls, [("echo", "continued")])

    def test_cancellation_stops_before_next_step(self):
        cancellation = AutomationCancellation()

        def cancel_after_first(value):
            self.calls.append(("echo", value))
            cancellation.cancel()
            return Result.success("first")

        self.registry.unregister("test.echo")
        self.registry.register(
            ToolMetadata(
                "test.echo", "Echo", schema(value="string"), OUTPUT,
                verification_strategy=VerificationStrategy.NOT_APPLICABLE,
            ),
            cancel_after_first,
        )
        routine = self.create([
            RoutineStep("test.echo", {"value": "one"}),
            RoutineStep("test.second", {"value": "two"}),
        ])

        execution = self.manager.run(routine.routine_id, cancellation=cancellation)

        self.assertEqual(execution.status, RoutineRunStatus.CANCELLED)
        self.assertEqual(self.calls, [("echo", "one")])
        self.assertEqual(execution.steps[-1].status, ResultStatus.CANCELLED)

    def test_manager_cancel_all_reaches_active_playback(self):
        entered = threading.Event()
        release = threading.Event()

        def slow(value):
            entered.set()
            release.wait(timeout=1)
            return Result.success("slow")

        self.registry.unregister("test.echo")
        self.registry.register(
            ToolMetadata(
                "test.echo", "Slow", schema(value="string"), OUTPUT,
                verification_strategy=VerificationStrategy.NOT_APPLICABLE,
            ),
            slow,
        )
        routine = self.create([
            RoutineStep("test.echo", {"value": "one"}),
            RoutineStep("test.second", {"value": "two"}),
        ])
        outcome = []
        thread = threading.Thread(target=lambda: outcome.append(self.manager.run(routine.routine_id)))
        thread.start()
        entered.wait(timeout=1)

        cancelled = self.manager.cancel_all()
        release.set()
        thread.join(timeout=2)

        self.assertEqual(cancelled, 1)
        self.assertEqual(outcome[0].status, RoutineRunStatus.CANCELLED)
        self.assertNotIn(("second", "two"), self.calls)

    def test_core_confirmation_is_still_required_during_playback(self):
        confirmations = ConfirmationManager()
        permissions = PermissionEngine(confirmations)
        registry = ToolRegistry(permission_authorizer=permissions.authorize)
        called = []
        metadata = ToolMetadata(
            "danger.change", "Dangerous", schema(target="string"), OUTPUT,
            permission=PermissionLevel.DESTRUCTIVE,
            destructive=True,
            requires_confirmation=True,
            verification_strategy=VerificationStrategy.NOT_APPLICABLE,
        )
        registry.register(metadata, lambda target: called.append(target) or Result.success("changed"))
        store = AutomationStore(":memory:")
        denied_manager = AutomationManager(registry, store)
        routine = denied_manager.create_routine(
            "Danger", "", (RoutineStep("danger.change", {"target": "exact"}),), confirmed=True
        )
        denied = denied_manager.run(routine.routine_id)
        self.assertEqual(denied.status, RoutineRunStatus.FAILED)
        self.assertEqual(called, [])

        def approve(tool_metadata, arguments):
            return confirmations.issue(
                action=tool_metadata.name,
                target=PermissionEngine.target_for(arguments),
                arguments=arguments,
            )

        approved_manager = AutomationManager(registry, store, confirmation_provider=approve)
        approved = approved_manager.run(routine.routine_id)
        store.close()

        self.assertEqual(approved.status, RoutineRunStatus.SUCCESS)
        self.assertEqual(called, ["exact"])

    def test_secret_and_schema_mismatches_are_rejected_before_save(self):
        with self.assertRaises(ValueError):
            self.create([RoutineStep("test.echo", {"value": "password=secretvalue123"})])
        with self.assertRaises(ValueError):
            self.create([RoutineStep("test.echo", {"unknown": "x"})])
        with self.assertRaises(TypeError):
            self.create([RoutineStep("test.echo", {"value": 3})])

    def test_phrase_and_event_triggers_only_match_approved_enabled_routines(self):
        phrase = self.create(
            [RoutineStep("test.echo", {"value": "phrase"})],
            triggers=(TriggerDefinition(TriggerKind.PHRASE, "Start Work!"),),
        )
        event_routine = self.manager.create_routine(
            "Event", "", (RoutineStep("test.echo", {"value": "event"}),),
            triggers=(TriggerDefinition(TriggerKind.EVENT, "VoiceSessionOpened"),),
            confirmed=True,
        )

        self.assertEqual(self.manager.triggers.match_phrase("start work")[0].routine_id, phrase.routine_id)
        self.assertEqual(self.manager.triggers.match_event("VoiceSessionOpened")[0].routine_id, event_routine.routine_id)
        self.manager.disable(phrase.routine_id)
        self.assertEqual(self.manager.triggers.match_phrase("start work"), ())

    def test_habit_detector_suggests_but_never_silently_creates(self):
        sequence = ("test.echo", "test.second")

        self.assertIsNone(self.manager.suggestions.observe(sequence))
        self.assertIsNone(self.manager.suggestions.observe(sequence))
        suggestion = self.manager.suggestions.observe(sequence)

        self.assertIsNotNone(suggestion)
        self.assertEqual(self.manager.list(), ())
        self.assertTrue(self.manager.suggestions.reject(suggestion.signature))
        self.assertIsNone(self.manager.suggestions.observe(sequence))

    def test_each_execution_is_recorded_for_audit_and_improvement(self):
        routine = self.create([RoutineStep("test.echo", {"value": "history"})])

        self.manager.run(routine.routine_id)

        row = self.store._connection.execute(
            "SELECT status, payload_json FROM automation_runs WHERE routine_id = ?",
            (routine.routine_id,),
        ).fetchone()
        self.assertEqual(row["status"], "success")
        self.assertIn("test.echo", row["payload_json"])


if __name__ == "__main__":
    unittest.main()
