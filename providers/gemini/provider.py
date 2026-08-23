"""Compatibility adapter around the existing Gemini client."""

from security.privacy import ProviderLocation

from ..models import (
    AICapability,
    AIRequest,
    AIResponse,
    ModelTier,
    ProviderCapabilities,
)


class GeminiProvider:
    name = "gemini"
    capabilities = ProviderCapabilities(
        frozenset({
            AICapability.TEXT,
            AICapability.TOOLS,
            AICapability.VISION,
            AICapability.STRUCTURED_OUTPUT,
        }),
        frozenset({ModelTier.FAST, ModelTier.STRONG, ModelTier.VISION}),
        ProviderLocation.CLOUD,
    )

    def generate(self, request: AIRequest) -> AIResponse:
        import gemini_client

        text = gemini_client.ask(request.prompt)
        model = (
            gemini_client.STRONG_MODEL
            if request.tier is ModelTier.STRONG
            else gemini_client.FAST_MODEL
        )
        return AIResponse(text, self.name, model)

    def cancel(self) -> None:
        import gemini_client

        gemini_client.cancel_active_requests()

    def health(self) -> tuple[bool, str]:
        try:
            import config

            configured = bool(getattr(config, "GEMINI_API_KEY", ""))
        except Exception as exc:
            return False, str(exc)
        return configured, "configured" if configured else "missing API key"
