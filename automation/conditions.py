"""Small declarative condition evaluator; never executes user code."""

from .models import ConditionOperator, RoutineCondition


def _resolve(source: str, context: dict[str, object]) -> tuple[bool, object | None]:
    current: object = context
    for part in source.split("."):
        if not isinstance(current, dict) or part not in current:
            return False, None
        current = current[part]
    return True, current


def evaluate_condition(condition: RoutineCondition | None, context: dict[str, object]) -> bool:
    if condition is None:
        return True
    exists, actual = _resolve(condition.source, context)
    operator = condition.operator
    if operator is ConditionOperator.EXISTS:
        return exists
    if operator is ConditionOperator.NOT_EXISTS:
        return not exists
    if not exists:
        return False
    if operator is ConditionOperator.EQUALS:
        return actual == condition.expected
    if operator is ConditionOperator.NOT_EQUALS:
        return actual != condition.expected
    if operator is ConditionOperator.TRUTHY:
        return bool(actual)
    if operator is ConditionOperator.FALSY:
        return not bool(actual)
    return False
