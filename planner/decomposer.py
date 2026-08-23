"""Deterministic decomposition for clear compound local commands."""

import re

from .intent_router import IntentKind, route_intent
from .models import ExecutionPlan, PlannedTask


_SAFE_PARALLEL = {IntentKind.DATETIME}


def decompose_compound(transcript: str) -> ExecutionPlan | None:
    pieces = re.split(r"\s+(and then|then|and)\s+", transcript, flags=re.I)
    if len(pieces) < 3:
        return None
    commands = pieces[0::2]
    separators = [item.lower() for item in pieces[1::2]]
    intents = [route_intent(command.strip()) for command in commands]
    if any(intent is None for intent in intents):
        return None
    if any(
        intent.kind in {IntentKind.STOP, IntentKind.SLEEP, IntentKind.QUIT}
        for intent in intents
    ):
        return None

    tasks: list[PlannedTask] = []
    for index, intent in enumerate(intents):
        dependencies: tuple[str, ...] = ()
        if index and separators[index - 1] in {"then", "and then"}:
            dependencies = (tasks[-1].task_id,)
        tasks.append(
            PlannedTask(
                intent=intent,
                dependencies=dependencies,
                parallel_safe=intent.kind in _SAFE_PARALLEL,
            )
        )
    return ExecutionPlan(transcript, tuple(tasks))
