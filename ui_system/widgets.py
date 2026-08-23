"""Thread-safe lifecycle registry for built-in dashboard widgets."""

import threading
from uuid import uuid4

from .models import WidgetDefinition, WidgetLifecycle, WidgetState


BUILTIN_WIDGETS = (
    WidgetDefinition("news", "WORLD // NEWS", (380, 300), live=True),
    WidgetDefinition("chart", "COMMODITIES // 1M", (360, 220), live=True),
    WidgetDefinition("feed", "LIVE FEED", (460, 300), live=True),
    WidgetDefinition("clock", "CLOCK", (300, 160), live=True),
    WidgetDefinition("assign", "ASSIGNMENTS // DUE", (380, 300)),
    WidgetDefinition("info", "INFO", (520, 360)),
    WidgetDefinition("map", "MAP", (560, 380)),
    WidgetDefinition("web", "WEB", (760, 540), live=True),
    WidgetDefinition("livemap", "MAP // LIVE", (640, 470), live=True),
    WidgetDefinition("camera", "CAMERA // LIVE", (520, 420), live=True),
    WidgetDefinition("diagnostics", "SYSTEM // DIAGNOSTICS", (720, 560), live=True),
    WidgetDefinition("memory", "MEMORY // CONTINUITY", (760, 580)),
    WidgetDefinition("plugins", "PLUGINS // HEALTH", (700, 520)),
    WidgetDefinition("settings", "SETTINGS // UI", (650, 540)),
)


class WidgetManager:
    def __init__(self, definitions: tuple[WidgetDefinition, ...] = BUILTIN_WIDGETS):
        self._definitions = {definition.widget_type: definition for definition in definitions}
        if len(self._definitions) != len(definitions):
            raise ValueError("Duplicate widget type")
        self._states: dict[str, WidgetState] = {}
        self._lock = threading.RLock()

    def definition(self, widget_type: str) -> WidgetDefinition:
        try:
            return self._definitions[widget_type]
        except KeyError as exc:
            raise KeyError(f"Unknown widget: {widget_type}") from exc

    def opening(self, widget_type: str, *, monitor_id: str | None = None) -> WidgetState:
        definition = self.definition(widget_type)
        with self._lock:
            current = self._states.get(widget_type)
            if current and current.lifecycle in {WidgetLifecycle.OPEN, WidgetLifecycle.OPENING}:
                return current
            state = WidgetState(
                f"widget_{uuid4().hex}", widget_type, WidgetLifecycle.OPENING,
                (0, 0, *definition.default_size), monitor_id,
                data_source=widget_type,
            )
            self._states[widget_type] = state
            return state

    def opened(self, widget_type: str, bounds: tuple[int, int, int, int] | None = None) -> WidgetState:
        with self._lock:
            state = self._states.get(widget_type) or self.opening(widget_type)
            state = WidgetState(
                state.widget_id, state.widget_type, WidgetLifecycle.OPEN,
                bounds or state.bounds, state.monitor_id, state.topmost,
                state.data_source, state.metadata,
            )
            self._states[widget_type] = state
            return state

    def closed(self, widget_type: str) -> WidgetState | None:
        with self._lock:
            state = self._states.get(widget_type)
            if state is None:
                return None
            closed = WidgetState(
                state.widget_id, state.widget_type, WidgetLifecycle.CLOSED,
                state.bounds, state.monitor_id, state.topmost,
                state.data_source, state.metadata,
            )
            self._states[widget_type] = closed
            return closed

    def failed(self, widget_type: str, error: str) -> WidgetState:
        with self._lock:
            state = self._states.get(widget_type) or self.opening(widget_type)
            failed = WidgetState(
                state.widget_id, state.widget_type, WidgetLifecycle.ERROR,
                state.bounds, state.monitor_id, state.topmost,
                state.data_source, {"error": error},
            )
            self._states[widget_type] = failed
            return failed

    def active(self) -> tuple[WidgetState, ...]:
        with self._lock:
            return tuple(
                state for state in self._states.values()
                if state.lifecycle not in {WidgetLifecycle.CLOSED, WidgetLifecycle.ERROR}
            )

    def snapshot(self) -> tuple[WidgetState, ...]:
        with self._lock:
            return tuple(self._states.values())
