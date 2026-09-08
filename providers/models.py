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
        if request.requires_tools and AICapability.TOOLS not in self.capabilities:
            # A text-only provider must never be handed a request that needs
            # to *do* something. Without this check a quota-exhausted turn
            # could fall through to the local Ollama model, which has no
            # tools at all, and it would answer as though it had performed
            # the action -- exactly the fabricated-success failure mode the
            # agent runtime exists to prevent.
            return False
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
    # 2026-09-08 (log-verified regression): this bounds the WHOLE agent turn,
    # not just the HTTP call -- GeminiProvider.generate runs the entire
    # model/tool loop, and that loop can legitimately block on a spoken
    # confirmation while it waits for a human to say yes or no. A 41.8s
    # confirmation plus a few model calls blew through the old 60s ceiling,
    # the router gave up on its only tool-capable provider, and the user
    # heard "No AI provider could safely handle that request" for a turn that
    # was working correctly and simply waiting on them.
    #
    # 300s is chosen to sit above any plausible human answer while still
    # catching a genuinely wedged provider. The proper fix is to bound the
    # model call itself rather than the turn; see AGENT_NOTES in loop.py.
    timeout_seconds: float = 300.0
    metadata: dict[str, object] = field(default_factory=dict)
    # True when the request may need to perform an action. Only providers
    # that actually expose tools may serve it.
    requires_tools: bool = False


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
