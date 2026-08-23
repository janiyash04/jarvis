"""Facade for creating, editing, approving, inspecting, and running routines."""

from dataclasses import replace
import threading

from tools import ToolRegistry

from .models import Routine, RoutineCondition, RoutineStep, TriggerDefinition, utc_now
from .playback import AutomationCancellation, ConfirmationProvider, RoutinePlayer
from .recorder import ProcedureRecorder
from .store import AutomationStore
from .suggestions import HabitDetector
from .triggers import TriggerRegistry
from .validation import StepValidator


class AutomationManager:
    def __init__(
        self,
        registry: ToolRegistry,
        store: AutomationStore,
        *,
        confirmation_provider: ConfirmationProvider | None = None,
    ):
        self.registry = registry
        self.store = store
        self.validator = StepValidator(registry)
        self.recorder = ProcedureRecorder(registry, store)
        self.player = RoutinePlayer(registry, store, confirmation_provider=confirmation_provider)
        self.triggers = TriggerRegistry(store)
        self.suggestions = HabitDetector(store)
        self._active_cancellations: set[AutomationCancellation] = set()
        self._lock = threading.RLock()

    def create_routine(
        self,
        name: str,
        description: str,
        steps: tuple[RoutineStep, ...],
        *,
        triggers: tuple[TriggerDefinition, ...] = (),
        confirmed: bool,
    ) -> Routine:
        if not confirmed:
            raise PermissionError("Saving a taught routine requires explicit user approval")
        if not name.strip() or not steps:
            raise ValueError("Routine name and at least one step are required")
        for step in steps:
            self.validator.validate(step)
        routine = Routine(
            name=name.strip(),
            description=description.strip(),
            steps=steps,
            triggers=triggers,
            enabled=True,
            user_approved=True,
        )
        return self.store.save_routine(routine)

    def inspect(self, identifier_or_name: str) -> Routine | None:
        return self.store.get_routine(identifier_or_name)

    def list(self) -> tuple[Routine, ...]:
        return self.store.list_routines()

    def edit_step(
        self,
        identifier_or_name: str,
        position: int,
        *,
        tool_name: str | None = None,
        arguments: dict[str, object] | None = None,
        condition: RoutineCondition | None = None,
        continue_on_failure: bool | None = None,
    ) -> Routine:
        routine = self._required(identifier_or_name)
        if position < 0 or position >= len(routine.steps):
            raise IndexError(position)
        steps = list(routine.steps)
        current = steps[position]
        replacement = RoutineStep(
            tool_name=tool_name or current.tool_name,
            arguments=dict(arguments) if arguments is not None else current.arguments,
            step_id=current.step_id,
            condition=condition if condition is not None else current.condition,
            continue_on_failure=(
                continue_on_failure
                if continue_on_failure is not None
                else current.continue_on_failure
            ),
        )
        self.validator.validate(replacement)
        steps[position] = replacement
        return self.store.save_routine(routine.revised(steps=tuple(steps)))

    def approve(self, identifier_or_name: str) -> Routine:
        routine = self._required(identifier_or_name)
        for step in routine.steps:
            self.validator.validate(step)
        approved = replace(
            routine,
            enabled=True,
            user_approved=True,
            updated_at=utc_now(),
        )
        return self.store.save_routine(approved)

    def disable(self, identifier_or_name: str) -> Routine:
        routine = self._required(identifier_or_name)
        disabled = replace(routine, enabled=False, updated_at=utc_now())
        return self.store.save_routine(disabled)

    def run(
        self,
        identifier_or_name: str,
        *,
        variables: dict[str, object] | None = None,
        cancellation: AutomationCancellation | None = None,
    ):
        cancellation = cancellation or AutomationCancellation()
        with self._lock:
            self._active_cancellations.add(cancellation)
        try:
            return self.player.execute(
                self._required(identifier_or_name),
                variables=variables,
                cancellation=cancellation,
            )
        finally:
            with self._lock:
                self._active_cancellations.discard(cancellation)

    def cancel_all(self) -> int:
        with self._lock:
            active = tuple(self._active_cancellations)
        for cancellation in active:
            cancellation.cancel()
        self.recorder.cancel()
        return len(active)

    def _required(self, identifier_or_name: str) -> Routine:
        routine = self.store.get_routine(identifier_or_name)
        if routine is None:
            raise KeyError(identifier_or_name)
        return routine

    def close(self) -> None:
        self.store.close()
