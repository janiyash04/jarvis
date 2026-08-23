"""Thread-safe AI provider registry."""

import threading

from .base import AIProvider


class ProviderRegistry:
    def __init__(self) -> None:
        self._providers: dict[str, AIProvider] = {}
        self._lock = threading.RLock()

    def register(self, provider: AIProvider) -> None:
        with self._lock:
            if provider.name in self._providers:
                raise ValueError(f"Provider already registered: {provider.name}")
            self._providers[provider.name] = provider

    def get(self, name: str) -> AIProvider:
        with self._lock:
            try:
                return self._providers[name]
            except KeyError:
                raise KeyError(f"Unknown provider: {name}") from None

    def list(self) -> tuple[AIProvider, ...]:
        with self._lock:
            return tuple(self._providers.values())
