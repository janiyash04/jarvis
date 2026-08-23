"""Events emitted when the central runtime state changes."""

from dataclasses import dataclass

from .state_models import RuntimeState


@dataclass(frozen=True)
class StateChanged:
    previous: RuntimeState
    current: RuntimeState
    changed_fields: frozenset[str]
    reason: str

