"""Explicit trigger definitions; matching never silently executes a routine."""

import re

from .models import Routine, TriggerKind
from .store import AutomationStore


def _normalize_phrase(value: str) -> str:
    return re.sub(r"[^a-z0-9\s]", "", value.lower()).strip()


class TriggerRegistry:
    def __init__(self, store: AutomationStore):
        self.store = store

    def match_phrase(self, phrase: str) -> tuple[Routine, ...]:
        normalized = _normalize_phrase(phrase)
        return tuple(
            routine
            for routine in self.store.list_routines(enabled_only=True)
            if any(
                trigger.enabled
                and trigger.kind is TriggerKind.PHRASE
                and _normalize_phrase(trigger.value) == normalized
                for trigger in routine.triggers
            )
        )

    def match_event(self, event_name: str) -> tuple[Routine, ...]:
        return tuple(
            routine
            for routine in self.store.list_routines(enabled_only=True)
            if any(
                trigger.enabled
                and trigger.kind is TriggerKind.EVENT
                and trigger.value == event_name
                for trigger in routine.triggers
            )
        )
