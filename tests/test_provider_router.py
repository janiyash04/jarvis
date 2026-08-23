import unittest

from core.result import ResultStatus
from providers import (
    AICapability,
    AIRequest,
    ModelTier,
    ProviderCapabilities,
    ProviderRegistry,
    ProviderRouter,
)
from providers.mock import MockProvider
from security import DataClassification, ProviderLocation, ProviderPrivacyPolicy


class FailingProvider(MockProvider):
    def generate(self, request):
        raise RuntimeError("offline")


class CloudMock(MockProvider):
    capabilities = ProviderCapabilities(
        frozenset({AICapability.TEXT}),
        frozenset({ModelTier.FAST}),
        ProviderLocation.CLOUD,
    )


class ProviderRouterTests(unittest.TestCase):
    def test_registry_rejects_duplicate_names(self):
        registry = ProviderRegistry()
        registry.register(MockProvider("mock"))
        with self.assertRaises(ValueError):
            registry.register(MockProvider("mock"))

    def test_preference_and_fallback_are_provider_neutral(self):
        registry = ProviderRegistry()
        failing = FailingProvider("primary")
        fallback = MockProvider("fallback", ["recovered"])
        registry.register(failing)
        registry.register(fallback)
        router = ProviderRouter(registry, ProviderPrivacyPolicy())
        response = router.generate(
            AIRequest("hello", preferred_provider="primary")
        )
        self.assertEqual(response.text, "recovered")
        self.assertEqual(response.provider, "fallback")

    def test_capability_and_tier_filtering(self):
        registry = ProviderRegistry()
        registry.register(MockProvider(responses=["strong answer"]))
        router = ProviderRouter(registry, ProviderPrivacyPolicy())
        response = router.generate(AIRequest("hard", tier=ModelTier.STRONG))
        self.assertEqual(response.status, ResultStatus.SUCCESS)
        unavailable = router.generate(
            AIRequest(
                "image",
                tier=ModelTier.VISION,
                required_capabilities=frozenset({AICapability.VISION}),
            )
        )
        self.assertEqual(unavailable.error_code, "NO_PROVIDER_AVAILABLE")

    def test_cloud_fallback_respects_privacy(self):
        registry = ProviderRegistry()
        cloud = CloudMock("cloud", ["should not run"])
        registry.register(cloud)
        router = ProviderRouter(
            registry,
            ProviderPrivacyPolicy(
                maximum_cloud_classification=DataClassification.PERSONAL
            ),
        )
        response = router.generate(
            AIRequest("private", classification=DataClassification.SENSITIVE)
        )
        self.assertEqual(response.error_code, "NO_PROVIDER_AVAILABLE")
        self.assertEqual(cloud.requests, [])

    def test_cancel_fans_out(self):
        registry = ProviderRegistry()
        one = MockProvider("one")
        two = MockProvider("two")
        registry.register(one)
        registry.register(two)
        router = ProviderRouter(registry, ProviderPrivacyPolicy())
        router.cancel_all()
        self.assertTrue(one.cancelled)
        self.assertTrue(two.cancelled)


if __name__ == "__main__":
    unittest.main()
