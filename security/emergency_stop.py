"""Best-effort fan-out cancellation that keeps the JARVIS runtime alive."""

from dataclasses import dataclass
from collections.abc import Callable
import threading


@dataclass(frozen=True)
class EmergencyStopResult:
    triggered: bool
    stopped: tuple[str, ...]
    failed: tuple[str, ...]


class EmergencyStopController:
    def __init__(self) -> None:
        self._callbacks: dict[str, Callable[[], object]] = {}
        self._lock = threading.RLock()

    def register(self, name: str, callback: Callable[[], object]) -> None:
        with self._lock:
            self._callbacks[name] = callback

    def trigger(self) -> EmergencyStopResult:
        with self._lock:
            callbacks = tuple(self._callbacks.items())
        stopped: list[str] = []
        failed: list[str] = []
        for name, callback in callbacks:
            try:
                callback()
                stopped.append(name)
            except Exception:
                failed.append(name)
        return EmergencyStopResult(True, tuple(stopped), tuple(failed))
