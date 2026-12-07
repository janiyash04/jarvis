"""Capability, preference, health, and privacy-aware provider routing."""

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

from core.result import ResultStatus
from performance.models import MetricName
from performance.runtime import performance_tracker
from security.privacy import ProviderPrivacyPolicy

from .models import AIRequest, AIResponse
from .registry import ProviderRegistry


def _explain_failure(errors: list[str]) -> str:
    """Turn the internal error list into something worth saying aloud."""
    if not errors:
        return "I couldn't find a model able to handle that safely."
    joined = " ".join(errors).lower()
    if "timeout" in joined:
        return "That took too long, so I stopped waiting on it."
    if "unhealthy" in joined:
        return "My language model isn't reachable at the moment."
    if any(token in joined for token in ("quota", "resource_exhausted", "429")):
        return "I've used up my model quota for now."
    if "privacy" in joined or "classification" in joined:
        return (
            "I stopped that one: handling it would have sent private "
            "information somewhere it isn't allowed to go."
        )
    return "I couldn't find a model able to handle that safely."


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
                    response = self._generate_with_timeout(provider, request)
            except FutureTimeout:
                # AIRequest.timeout_seconds was previously declared and never
                # enforced: a provider that hung held the turn open forever,
                # with the voice loop stuck in "thinking". Time it out and try
                # the next candidate instead.
                errors.append(f"{provider.name}:timeout")
                try:
                    provider.cancel()
                except Exception:
                    pass
                continue
            except Exception as exc:
                errors.append(f"{provider.name}:{type(exc).__name__}")
                continue
            if response.status is ResultStatus.SUCCESS:
                return response
            errors.append(f"{provider.name}:{response.error_code or response.status.value}")
        # Say what actually went wrong. "No provider could safely handle that"
        # is accurate only when providers were *excluded*; when the one
        # capable provider simply timed out or errored, that sentence sends
        # the user hunting for a configuration problem that doesn't exist.
        return AIResponse(
            text=_explain_failure(errors),
            provider="none",
            model="none",
            status=ResultStatus.FAILED,
            error_code="NO_PROVIDER_AVAILABLE",
            finish_reason=";".join(errors),
        )

    @staticmethod
    def _generate_with_timeout(provider, request: AIRequest):
        """Bound a provider call by the request's declared timeout.

        The worker thread is not killable, so a hung provider still leaks a
        thread; what this guarantees is that the *caller* is released and the
        turn can fail over or report honestly rather than hanging silently.
        """
        timeout = getattr(request, "timeout_seconds", None)
        if not timeout or timeout <= 0:
            return provider.generate(request)

        executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix=f"provider-{provider.name}"
        )
        try:
            future = executor.submit(provider.generate, request)
            try:
                return future.result(timeout=timeout)
            except FutureTimeout:
                # 2026-10-08 (live log 18:40-18:46): a computer-use run is a
                # legitimately long tool call. The router gave up at 300 s and
                # said "I stopped waiting" while the run kept clicking on the
                # screen. While one is active, keep waiting (bounded by its own
                # 15-minute limit) instead of orphaning it.
                try:
                    import computer_use
                    extra = computer_use.MAX_SECONDS + 120
                except Exception:
                    computer_use = None
                    extra = 0
                waited = 0.0
                while computer_use is not None and computer_use.is_running() and waited < extra:
                    try:
                        return future.result(timeout=5.0)
                    except FutureTimeout:
                        waited += 5.0
                if future.done():
                    return future.result()
                raise
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

    def cancel_all(self) -> None:
        for provider in self._registry.list():
            try:
                provider.cancel()
            except Exception:
                pass
