"""Shared provider request, response, capability, and usage models."""

from dataclasses import dataclass, field
from enum import Enum

from core.result import ResultStatus
from security.privacy import DataClassification, ProviderLocation


class AICapability(str, Enum):
    TEXT = "text"
    STREAMING = "streaming"
    TOOLS = "tools"
    VISION = "vision"
    STRUCTURED_OUTPUT = "structured_output"


class ModelTier(str, Enum):
    FAST = "fast"
    STRONG = "strong"
    VISION = "vision"


@dataclass(frozen=True)
class ProviderCapabilities:
    capabilities: frozenset[AICapability]
    tiers: frozenset[ModelTier]
    location: ProviderLocation

    def supports(self, request: "AIRequest") -> bool:
        return (
            request.required_capabilities <= self.capabilities
            and request.tier in self.tiers
        )


@dataclass(frozen=True)
class AIRequest:
    prompt: str
    tier: ModelTier = ModelTier.FAST
    required_capabilities: frozenset[AICapability] = frozenset({AICapability.TEXT})
    classification: DataClassification = DataClassification.PERSONAL
    preferred_provider: str | None = None
    timeout_seconds: float = 60.0
    metadata: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class AIUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0


@dataclass(frozen=True)
class AIResponse:
    text: str
    provider: str
    model: str
    status: ResultStatus = ResultStatus.SUCCESS
    usage: AIUsage = field(default_factory=AIUsage)
    finish_reason: str | None = None
    error_code: str | None = None
