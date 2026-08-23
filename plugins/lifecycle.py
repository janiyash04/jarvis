"""Bounded lifecycle execution so plugin failures cannot block JARVIS."""

import asyncio
from concurrent.futures import ThreadPoolExecutor, TimeoutError
import inspect

from .errors import PluginLifecycleError
from .models import PluginHealth, PluginHealthStatus


class LifecycleRunner:
    def __init__(self, *, timeout_seconds: float = 3.0):
        if timeout_seconds <= 0:
            raise ValueError("Lifecycle timeout must be positive")
        self.timeout_seconds = timeout_seconds

    def call(self, instance: object, hook_name: str, *arguments: object) -> object | None:
        hook = getattr(instance, hook_name, None)
        if hook is None:
            return None
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"plugin-{hook_name}")

        def invoke():
            result = hook(*arguments)
            if inspect.isawaitable(result):
                return asyncio.run(result)
            return result

        future = executor.submit(invoke)
        try:
            result = future.result(timeout=self.timeout_seconds)
        except TimeoutError as exc:
            future.cancel()
            executor.shutdown(wait=False, cancel_futures=True)
            raise PluginLifecycleError(f"{hook_name} timed out") from exc
        except Exception as exc:
            executor.shutdown(wait=False, cancel_futures=True)
            raise PluginLifecycleError(
                f"{hook_name} failed with {type(exc).__name__}: {exc}"
            ) from exc
        executor.shutdown(wait=True)
        return result

    def health(self, instance: object) -> PluginHealth:
        try:
            result = self.call(instance, "health_check")
        except PluginLifecycleError as exc:
            return PluginHealth(PluginHealthStatus.UNHEALTHY, str(exc))
        if result is None:
            return PluginHealth(PluginHealthStatus.UNKNOWN, "No health check implemented")
        if not isinstance(result, PluginHealth):
            return PluginHealth(
                PluginHealthStatus.UNHEALTHY,
                "health_check returned an invalid result",
            )
        return result
