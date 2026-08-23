"""Deterministic provider for offline tests."""

from security.privacy import ProviderLocation

from ..models import (
    AICapability,
    AIRequest,
    AIResponse,
    ModelTier,
    ProviderCapabilities,
)


class MockProvider:
    capabilities = ProviderCapabilities(
        frozenset({AICapability.TEXT, AICapability.STRUCTURED_OUTPUT}),
        frozenset({ModelTier.FAST, ModelTier.STRONG}),
        ProviderLocation.LOCAL,
    )

    def __init__(self, name: str = "mock", responses: list[str] | None = None) -> None:
        self.name = name
        self._responses = list(responses or ["mock response"])
        self.requests: list[AIRequest] = []
        self.cancelled = False

    def generate(self, request: AIRequest) -> AIResponse:
        self.requests.append(request)
        if not self._responses:
            raise RuntimeError("No mock responses remain")
        return AIResponse(self._responses.pop(0), self.name, "mock-model")

    def cancel(self) -> None:
        self.cancelled = True

    def health(self) -> tuple[bool, str]:
        return True, "ready"
