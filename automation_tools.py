"""Gemini-facing teach-mode tools backed by inspectable automation models."""

import json

from automation import RoutineCondition, RoutineStep, TriggerDefinition, TriggerKind
from automation.models import ConditionOperator
from automation.runtime import get_automation_manager


def _parse_steps(steps_json: str) -> tuple[RoutineStep, ...]:
    data = json.loads(steps_json)
    if not isinstance(data, list):
        raise ValueError("steps_json must contain a JSON list")
    steps = []
    for value in data:
        if not isinstance(value, dict) or not isinstance(value.get("tool_name"), str):
            raise ValueError("Each step needs tool_name and an arguments object")
        arguments = value.get("arguments", {})
        if not isinstance(arguments, dict):
            raise ValueError("Each step's arguments must be an object")
        raw_condition = value.get("condition")
        condition = None
        if raw_condition is not None:
            if not isinstance(raw_condition, dict):
                raise ValueError("condition must be an object")
            condition = RoutineCondition(
                source=str(raw_condition["source"]),
                operator=ConditionOperator(str(raw_condition["operator"])),
                expected=raw_condition.get("expected"),
            )
        steps.append(RoutineStep(
            tool_name=value["tool_name"],
            arguments=arguments,
            condition=condition,
            continue_on_failure=bool(value.get("continue_on_failure", False)),
        ))
    return tuple(steps)


def teach_routine(
    name: str,
    steps_json: str,
    description: str = "",
    trigger_phrase: str = "",
) -> str:
    """Saves an inspectable reusable workflow after explicit confirmation.

    Use core tool IDs such as app.open, url.open, dashboard.show,
    dashboard.minimize, camera.open, camera.close, file.read, file.write,
    clipboard.read, clipboard.write, media.control, or datetime.current.

    Args:
        name: Short routine name.
        steps_json: JSON list of {tool_name, arguments, optional condition,
            optional continue_on_failure} objects.
        description: What the routine does.
        trigger_phrase: Optional exact phrase that can later identify it.
    """
    try:
        steps = _parse_steps(steps_json)
    except Exception as exc:
        return f"Routine definition is invalid: {exc}"
    import voice

    summary = ", then ".join(step.tool_name for step in steps)
    if not voice.confirm(f"Save the routine '{name}' with these steps: {summary}?"):
        return "Routine was not saved because confirmation was not granted."
    triggers = (
        (TriggerDefinition(TriggerKind.PHRASE, trigger_phrase.strip()),)
        if trigger_phrase.strip()
        else ()
    )
    try:
        routine = get_automation_manager().create_routine(
            name, description, steps, triggers=triggers, confirmed=True
        )
    except Exception as exc:
        return f"Routine could not be saved: {exc}"
    return f"Saved and enabled routine '{routine.name}' with {len(routine.steps)} inspectable step(s)."


def list_taught_routines() -> str:
    """Lists saved routines with approval, enable, and revision state."""
    routines = get_automation_manager().list()
    if not routines:
        return "No taught routines are saved."
    return "\n".join(
        f"{routine.routine_id}: {routine.name} — {len(routine.steps)} step(s), "
        f"revision {routine.revision}, enabled={routine.enabled}, approved={routine.user_approved}"
        for routine in routines
    )


def inspect_taught_routine(name_or_id: str) -> str:
    """Returns the exact tools, arguments, conditions, and triggers in a routine."""
    routine = get_automation_manager().inspect(name_or_id)
    if routine is None:
        return f"No routine matched '{name_or_id}'."
    return json.dumps(routine.as_dict(), indent=2, sort_keys=True)


def edit_taught_routine_step(name_or_id: str, position: int, replacement_json: str) -> str:
    """Edits one zero-based routine step and disables it pending reapproval."""
    try:
        value = json.loads(replacement_json)
        if not isinstance(value, dict):
            raise ValueError("replacement_json must be an object")
        routine = get_automation_manager().edit_step(
            name_or_id,
            int(position),
            tool_name=value.get("tool_name"),
            arguments=value.get("arguments"),
            continue_on_failure=value.get("continue_on_failure"),
        )
    except Exception as exc:
        return f"Routine step could not be edited: {exc}"
    return f"Updated revision {routine.revision}; the routine is disabled until explicitly reapproved."


def approve_taught_routine(name_or_id: str) -> str:
    """Reapproves and enables an inspected routine after an edit."""
    import voice

    routine = get_automation_manager().inspect(name_or_id)
    if routine is None:
        return f"No routine matched '{name_or_id}'."
    if not voice.confirm(
        f"Approve revision {routine.revision} of '{routine.name}' with {len(routine.steps)} step(s)?"
    ):
        return "Routine remains disabled because approval was not granted."
    try:
        routine = get_automation_manager().approve(name_or_id)
    except Exception as exc:
        return f"Routine could not be approved: {exc}"
    return f"Routine '{routine.name}' is approved and enabled."


def run_taught_routine(name_or_id: str, variables_json: str = "{}") -> str:
    """Runs an approved routine through normal permission and verification checks."""
    try:
        variables = json.loads(variables_json)
        if not isinstance(variables, dict):
            raise ValueError("variables_json must be an object")
        execution = get_automation_manager().run(name_or_id, variables=variables)
    except Exception as exc:
        return f"Routine could not run: {exc}"
    return execution.message


def disable_taught_routine(name_or_id: str) -> str:
    """Disables a saved routine without deleting its inspectable definition."""
    try:
        routine = get_automation_manager().disable(name_or_id)
    except Exception as exc:
        return f"Routine could not be disabled: {exc}"
    return f"Routine '{routine.name}' is disabled."
