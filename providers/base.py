"""AI provider protocol."""

from typing import Protocol

from .models import AIRequest, AIResponse, ProviderCapabilities


class AIProvider(Protocol):
    name: str
    capabilities: ProviderCapabilities

    def generate(self, request: AIRequest) -> AIResponse: ...

    def cancel(self) -> None: ...

    def health(self) -> tuple[bool, str]: ...
