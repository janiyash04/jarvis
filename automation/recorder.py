"""Record verified Tool Registry actions into an explicitly approved routine."""

from dataclasses import dataclass, field
import threading

from core import ResultStatus
from tools import ToolResult, ToolRegistry

from .models import Routine, RoutineStep, TriggerDefinition
from .store import AutomationStore
from .validation import StepValidator


@dataclass
class RecordingSession:
    name: str
    description: str
    steps: list[RoutineStep] = field(default_factory=list)


class ProcedureRecorder:
    def __init__(self, registry: ToolRegistry, store: AutomationStore):
        self.registry = registry
        self.store = store
        self.validator = StepValidator(registry)
        self._session: RecordingSession | None = None
        self._lock = threading.RLock()

    @property
    def recording(self) -> bool:
        with self._lock:
            return self._session is not None

    def start(self, name: str, description: str = "") -> None:
        if not name.strip():
            raise ValueError("Routine name cannot be empty")
        with self._lock:
            if self._session is not None:
                raise RuntimeError("A routine recording is already active")
            self._session = RecordingSession(name.strip(), description.strip())

    def capture_execution(
        self,
        tool_name: str,
        arguments: dict[str, object],
        result: ToolResult,
        *,
        condition=None,
        continue_on_failure: bool = False,
    ) -> RoutineStep:
        with self._lock:
            if self._session is None:
                raise RuntimeError("No routine recording is active")
            if result.tool_name != tool_name:
                raise ValueError("Captured result does not match the recorded tool")
            if result.status is not ResultStatus.SUCCESS:
                raise ValueError("Only successfully verified actions can be recorded")
            if result.verification is None or not result.verification.verified:
                raise ValueError("Only successfully verified actions can be recorded")
            step = RoutineStep(
                tool_name=tool_name,
                arguments=dict(arguments),
                condition=condition,
                continue_on_failure=continue_on_failure,
            )
            self.validator.validate(step)
            self._session.steps.append(step)
            return step

    def finish(
        self,
        *,
        confirmed: bool,
        triggers: tuple[TriggerDefinition, ...] = (),
    ) -> Routine | None:
        with self._lock:
            session = self._session
            self._session = None
        if session is None:
            raise RuntimeError("No routine recording is active")
        if not confirmed:
            return None
        if not session.steps:
            raise ValueError("A routine must contain at least one verified action")
        routine = Routine(
            name=session.name,
            description=session.description,
            steps=tuple(session.steps),
            triggers=triggers,
            enabled=True,
            user_approved=True,
        )
        return self.store.save_routine(routine)

    def cancel(self) -> bool:
        with self._lock:
            was_recording = self._session is not None
            self._session = None
            return was_recording
