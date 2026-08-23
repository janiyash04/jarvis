"""Conservative repeated-sequence detection that only proposes routines."""

import hashlib

from .models import RoutineSuggestion, SuggestionStatus
from .store import AutomationStore


class HabitDetector:
    def __init__(self, store: AutomationStore, *, threshold: int = 3):
        if threshold < 2:
            raise ValueError("Suggestion threshold must be at least two")
        self.store = store
        self.threshold = threshold

    def observe(self, tool_names: tuple[str, ...]) -> RoutineSuggestion | None:
        if len(tool_names) < 2:
            return None
        signature = hashlib.sha256("\0".join(tool_names).encode("utf-8")).hexdigest()
        suggestion = self.store.observe_signature(signature, tool_names)
        if suggestion.status is SuggestionStatus.REJECTED:
            return None
        if suggestion.occurrences < self.threshold:
            return None
        self.store.set_suggestion_status(signature, SuggestionStatus.SUGGESTED)
        return RoutineSuggestion(
            signature, tool_names, suggestion.occurrences, SuggestionStatus.SUGGESTED
        )

    def reject(self, signature: str) -> bool:
        return self.store.set_suggestion_status(signature, SuggestionStatus.REJECTED)

    def accept(self, signature: str) -> bool:
        return self.store.set_suggestion_status(signature, SuggestionStatus.ACCEPTED)
