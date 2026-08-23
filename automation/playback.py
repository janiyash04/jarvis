"""Sequential, cancellable routine playback through the core Tool Registry."""

from collections.abc import Callable
import re
import threading

from core import ResultStatus
from tools import CancellationToken, ToolMetadata, ToolRegistry

from .conditions import evaluate_condition
from .models import (
    Routine,
    RoutineExecution,
    RoutineRunStatus,
    RoutineStepExecution,
    utc_now,
)
from .store import AutomationStore
from .validation import StepValidator


ConfirmationProvider = Callable[[ToolMetadata, dict[str, object]], object | None]
_VARIABLE = re.compile(r"\$\{([A-Za-z0-9_.-]+)\}")


class AutomationCancellation:
    def __init__(self):
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()


def _lookup(path: str, variables: dict[str, object]) -> object:
    current: object = variables
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            raise KeyError(path)
        current = current[part]
    return current


def _substitute(value: object, variables: dict[str, object]) -> object:
    if isinstance(value, dict):
        return {key: _substitute(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [_substitute(item, variables) for item in value]
    if not isinstance(value, str):
        return value
    exact = _VARIABLE.fullmatch(value)
    if exact:
        return _lookup(exact.group(1), variables)
    return _VARIABLE.sub(lambda match: str(_lookup(match.group(1), variables)), value)


class RoutinePlayer:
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
        self.confirmation_provider = confirmation_provider

    def execute(
        self,
        routine: Routine,
        *,
        variables: dict[str, object] | None = None,
        cancellation: AutomationCancellation | None = None,
    ) -> RoutineExecution:
        if not routine.enabled or not routine.user_approved:
            raise PermissionError("Routine must be explicitly approved and enabled")
        variables = dict(variables or {})
        context: dict[str, object] = {"variables": variables, "steps": {}}
        cancellation = cancellation or AutomationCancellation()
        started_at = utc_now()
        executions: list[RoutineStepExecution] = []

        for step in routine.steps:
            if cancellation.cancelled:
                executions.append(RoutineStepExecution(
                    step.step_id, step.tool_name, ResultStatus.CANCELLED, "Cancelled before execution", "CANCELLED"
                ))
                break
            if not evaluate_condition(step.condition, context):
                executions.append(RoutineStepExecution(
                    step.step_id, step.tool_name, ResultStatus.SKIPPED, "Condition was not satisfied"
                ))
                continue
            arguments = _substitute(step.arguments, variables)
            executable_step = type(step)(
                tool_name=step.tool_name,
                arguments=arguments,
                step_id=step.step_id,
                condition=step.condition,
                continue_on_failure=step.continue_on_failure,
            )
            metadata = self.validator.validate(executable_step)
            confirmation_token = None
            if metadata.requires_confirmation or metadata.destructive or metadata.permission.value in {
                "destructive", "external", "administrative"
            }:
                if self.confirmation_provider is not None:
                    confirmation_token = self.confirmation_provider(metadata, arguments)
            core_token = CancellationToken()
            if cancellation.cancelled:
                core_token.cancel()
            result = self.registry.execute(
                step.tool_name,
                cancellation_token=core_token,
                confirmation_token=confirmation_token,
                **arguments,
            )
            executions.append(RoutineStepExecution(
                step.step_id, step.tool_name, result.status, result.message, result.error_code
            ))
            context["steps"][step.step_id] = result.as_dict()
            if result.status not in {ResultStatus.SUCCESS, ResultStatus.PARTIAL, ResultStatus.SKIPPED}:
                if not step.continue_on_failure:
                    break

        status = self._status(tuple(executions), cancellation.cancelled)
        execution = RoutineExecution(routine.routine_id, status, tuple(executions), started_at, utc_now())
        self.store.record_run(execution)
        return execution

    @staticmethod
    def _status(steps: tuple[RoutineStepExecution, ...], cancelled: bool) -> RoutineRunStatus:
        if cancelled or any(step.status is ResultStatus.CANCELLED for step in steps):
            return RoutineRunStatus.CANCELLED
        successful = sum(step.status in {ResultStatus.SUCCESS, ResultStatus.SKIPPED} for step in steps)
        if successful == len(steps) and all(step.status is not ResultStatus.PARTIAL for step in steps):
            return RoutineRunStatus.SUCCESS
        if successful or any(step.status is ResultStatus.PARTIAL for step in steps):
            return RoutineRunStatus.PARTIAL
        return RoutineRunStatus.FAILED
