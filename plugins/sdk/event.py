"""Failure-isolated plugin event subscriptions."""

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from dataclasses import dataclass
import inspect
import threading

from plugins.errors import PluginPermissionError


@dataclass(frozen=True)
class EventSubscriptionSpec:
    event_name: str
    timeout_seconds: float = 2.0


@dataclass(frozen=True)
class EventDelivery:
    plugin_id: str
    event_name: str
    succeeded: bool
    error: str | None = None


def subscribe(event_name: str, *, timeout_seconds: float = 2.0):
    if not event_name or timeout_seconds <= 0:
        raise ValueError("Event name and positive timeout are required")
    spec = EventSubscriptionSpec(event_name, timeout_seconds)

    def decorate(function):
        setattr(function, "__jarvis_plugin_event__", spec)
        return function

    return decorate


class PluginEventHub:
    def __init__(self):
        self._subscriptions: dict[str, list[tuple[str, Callable, float]]] = {}
        self._lock = threading.RLock()

    def subscribe(self, plugin_id: str, event_name: str, handler: Callable, timeout: float) -> None:
        with self._lock:
            self._subscriptions.setdefault(event_name, []).append((plugin_id, handler, timeout))

    def unsubscribe_plugin(self, plugin_id: str) -> None:
        with self._lock:
            for event_name in tuple(self._subscriptions):
                remaining = [item for item in self._subscriptions[event_name] if item[0] != plugin_id]
                if remaining:
                    self._subscriptions[event_name] = remaining
                else:
                    del self._subscriptions[event_name]

    def publish(self, event_name: str, event: object) -> tuple[EventDelivery, ...]:
        with self._lock:
            subscriptions = tuple(self._subscriptions.get(event_name, ()))
        deliveries = []
        for plugin_id, handler, timeout in subscriptions:
            executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"plugin-event-{plugin_id}")

            def invoke():
                result = handler(event)
                if inspect.isawaitable(result):
                    return asyncio.run(result)
                return result

            future = executor.submit(invoke)
            try:
                future.result(timeout=timeout)
            except TimeoutError:
                future.cancel()
                deliveries.append(EventDelivery(plugin_id, event_name, False, "handler timed out"))
                executor.shutdown(wait=False, cancel_futures=True)
            except Exception as exc:
                deliveries.append(EventDelivery(plugin_id, event_name, False, f"{type(exc).__name__}: {exc}"))
                executor.shutdown(wait=False, cancel_futures=True)
            else:
                deliveries.append(EventDelivery(plugin_id, event_name, True))
                executor.shutdown(wait=True)
        return tuple(deliveries)


class PluginEventBus:
    def __init__(self, plugin_id: str, hub: PluginEventHub, *, declared_events: tuple[str, ...]):
        self.plugin_id = plugin_id
        self._hub = hub
        self._declared = frozenset(declared_events)

    def register(self, handler) -> str:
        spec = getattr(handler, "__jarvis_plugin_event__", None)
        if not isinstance(spec, EventSubscriptionSpec):
            raise ValueError("Plugin event handler must use @subscribe")
        if spec.event_name not in self._declared:
            raise PluginPermissionError(
                f"Event is not declared in the manifest: {spec.event_name}"
            )
        self._hub.subscribe(self.plugin_id, spec.event_name, handler, spec.timeout_seconds)
        return spec.event_name

    def unregister_all(self) -> None:
        self._hub.unsubscribe_plugin(self.plugin_id)
