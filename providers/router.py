"""Capability, preference, health, and privacy-aware provider routing."""

from core.result import ResultStatus
from performance.models import MetricName
from performance.runtime import performance_tracker
from security.privacy import ProviderPrivacyPolicy

from .models import AIRequest, AIResponse
from .registry import ProviderRegistry


class ProviderRouter:
    def __init__(
        self,
        registry: ProviderRegistry,
        privacy: ProviderPrivacyPolicy,
    ) -> None:
        self._registry = registry
        self._privacy = privacy

    def generate(self, request: AIRequest) -> AIResponse:
        candidates = list(self._registry.list())
        if request.preferred_provider:
            candidates.sort(
                key=lambda item: item.name != request.preferred_provider
            )
        errors: list[str] = []
        for provider in candidates:
            if not provider.capabilities.supports(request):
                continue
            privacy = self._privacy.authorize(
                request.classification,
                provider.capabilities.location,
            )
            if not privacy.allowed:
                errors.append(f"{provider.name}:{privacy.error_code}")
                continue
            healthy, reason = provider.health()
            if not healthy:
                errors.append(f"{provider.name}:unhealthy:{reason}")
                continue
            try:
                with performance_tracker.timer(
                    MetricName.PROVIDER,
                    tags={"provider": provider.name, "tier": request.tier.value},
                ):
                    response = provider.generate(request)
            except Exception as exc:
                errors.append(f"{provider.name}:{type(exc).__name__}")
                continue
            if response.status is ResultStatus.SUCCESS:
                return response
            errors.append(f"{provider.name}:{response.error_code or response.status.value}")
        return AIResponse(
            text="No AI provider could safely handle that request.",
            provider="none",
            model="none",
            status=ResultStatus.FAILED,
            error_code="NO_PROVIDER_AVAILABLE",
            finish_reason=";".join(errors),
        )

    def cancel_all(self) -> None:
        for provider in self._registry.list():
            try:
                provider.cancel()
            except Exception:
                pass
