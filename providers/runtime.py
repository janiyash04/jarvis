"""Configured provider registry and router."""

from security.runtime import provider_privacy

from .gemini import GeminiProvider
from .ollama import OllamaProvider
from .registry import ProviderRegistry
from .router import ProviderRouter


provider_registry = ProviderRegistry()
provider_registry.register(GeminiProvider())
# 2026-07-15: local tier. Registered AFTER Gemini so ordinary routing is
# unchanged; the router only reaches it when Gemini raises/fails or when a
# request's privacy classification rules the cloud out. Health-gated: if
# Ollama isn't running, it's skipped in ~1.5s.
provider_registry.register(OllamaProvider())
provider_router = ProviderRouter(provider_registry, provider_privacy)
