"""Thread-safe single source of truth for current runtime state."""

import logging
import threading
from collections.abc import Callable
from dataclasses import replace

from .events import StateChanged
from .ids import new_request_id, new_session_id
from .state_models import (
    LifecycleState,
    RuntimeState,
    TaskState,
    UIMode,
    VisionState,
    VoiceState,
)

logger = logging.getLogger(__name__)


class InvalidStateTransition(ValueError):
    """Raised when a requested UI mode transition violates the UI contract."""


_ALLOWED_UI_TRANSITIONS: dict[UIMode, frozenset[UIMode]] = {
    UIMode.HIDDEN: frozenset({
        UIMode.MINIMIZED,
        UIMode.ORB,
        UIMode.FULL_DASHBOARD,
        UIMode.KIOSK,
    }),
    UIMode.MINIMIZED: frozenset({
        UIMode.HIDDEN,
        UIMode.ORB,
        UIMode.WIDGETS,
        UIMode.FULL_DASHBOARD,
        UIMode.KIOSK,
    }),
    UIMode.ORB: frozenset({
        UIMode.HIDDEN,
        UIMode.MINIMIZED,
        UIMode.FULL_DASHBOARD,
        UIMode.KIOSK,
    }),
    UIMode.WIDGETS: frozenset({UIMode.MINIMIZED, UIMode.FULL_DASHBOARD}),
    UIMode.FULL_DASHBOARD: frozenset({
        UIMode.HIDDEN,
        UIMode.MINIMIZED,
        UIMode.ORB,
        UIMode.WIDGETS,
        UIMode.KIOSK,
    }),
    UIMode.KIOSK: frozenset({
        UIMode.HIDDEN,
        UIMode.MINIMIZED,
        UIMode.ORB,
        UIMode.FULL_DASHBOARD,
    }),
}


class StateManager:
    """Owns an immutable snapshot and publishes typed change events."""

    def __init__(self, initial: RuntimeState | None = None):
        self._state = initial or RuntimeState()
        self._lock = threading.RLock()
        self._subscribers: list[Callable[[StateChanged], None]] = []

    def snapshot(self) -> RuntimeState:
        with self._lock:
            return self._state

    def subscribe(self, handler: Callable[[StateChanged], None]) -> Callable[[], None]:
        with self._lock:
            self._subscribers.append(handler)

        def unsubscribe() -> None:
            with self._lock:
                if handler in self._subscribers:
                    self._subscribers.remove(handler)

        return unsubscribe

    def _update(self, *, reason: str, **changes: object) -> RuntimeState:
        with self._lock:
            previous = self._state
            actual = {
                name: value
                for name, value in changes.items()
                if getattr(previous, name) != value
            }
            if not actual:
                return previous
            current = replace(previous, **actual, version=previous.version + 1)
            self._state = current
            subscribers = tuple(self._subscribers)

        event = StateChanged(previous, current, frozenset(actual), reason)
        for handler in subscribers:
            try:
                handler(event)
            except Exception:
                logger.exception("State subscriber failed")
        return current

    def set_lifecycle(self, state: LifecycleState, *, reason: str = "lifecycle") -> RuntimeState:
        return self._update(reason=reason, lifecycle=state)

    def set_voice_state(self, state: VoiceState, *, reason: str = "voice") -> RuntimeState:
        # Voice transitions deliberately never alter ui_mode.
        return self._update(reason=reason, voice_state=state)

    def set_vision_state(self, state: VisionState, *, reason: str = "vision") -> RuntimeState:
        # Vision transitions deliberately never alter ui_mode or voice_state.
        return self._update(reason=reason, vision_state=state)

    def set_ui_mode(self, mode: UIMode, *, reason: str = "explicit_ui_action") -> RuntimeState:
        with self._lock:
            previous = self._state
            current_mode = previous.ui_mode
            if mode == current_mode:
                return self._state
            if mode not in _ALLOWED_UI_TRANSITIONS[current_mode]:
                raise InvalidStateTransition(
                    f"UI mode cannot change from {current_mode.value} to {mode.value}"
                )
            current = replace(previous, ui_mode=mode, version=previous.version + 1)
            self._state = current
            subscribers = tuple(self._subscribers)

        event = StateChanged(previous, current, frozenset({"ui_mode"}), reason)
        for handler in subscribers:
            try:
                handler(event)
            except Exception:
                logger.exception("State subscriber failed")
        return current

    def start_session(self) -> str:
        session_id = new_session_id()
        self._update(reason="voice_session_started", session_id=session_id, request_id=None)
        return session_id

    def end_session(self) -> RuntimeState:
        return self._update(
            reason="voice_session_ended",
            session_id=None,
            request_id=None,
            plan_id=None,
            task_id=None,
        )

    def begin_request(self) -> str:
        request_id = new_request_id()
        self._update(reason="request_started", request_id=request_id)
        return request_id

    def complete_request(self) -> RuntimeState:
        return self._update(reason="request_completed", request_id=None, plan_id=None, task_id=None)

    def set_active_project(self, project_id: str | None) -> RuntimeState:
        return self._update(reason="active_project_changed", active_project=project_id)

    def begin_plan(self, plan_id: str) -> RuntimeState:
        return self._update(reason="plan_started", plan_id=plan_id, task_state=TaskState.CREATED)

    def begin_task(self, task_id: str) -> RuntimeState:
        return self._update(reason="task_started", task_id=task_id, task_state=TaskState.RUNNING)

    def complete_plan(self, state: TaskState) -> RuntimeState:
        return self._update(
            reason="plan_completed",
            plan_id=None,
            task_id=None,
            task_state=state,
        )
