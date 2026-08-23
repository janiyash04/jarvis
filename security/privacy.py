"""Provider data-classification and cloud-fallback policy."""

from dataclasses import dataclass
from enum import IntEnum, Enum


class DataClassification(IntEnum):
    PUBLIC = 0
    PERSONAL = 1
    SENSITIVE = 2
    SECRET = 3


class ProviderLocation(str, Enum):
    LOCAL = "local"
    CLOUD = "cloud"


@dataclass(frozen=True)
class ProviderPrivacyDecision:
    allowed: bool
    error_code: str | None = None
    reason: str = ""


class ProviderPrivacyPolicy:
    def __init__(
        self,
        *,
        cloud_enabled: bool = True,
        maximum_cloud_classification: DataClassification = DataClassification.PERSONAL,
    ) -> None:
        self.cloud_enabled = cloud_enabled
        self.maximum_cloud_classification = maximum_cloud_classification

    def authorize(
        self,
        classification: DataClassification,
        location: ProviderLocation,
    ) -> ProviderPrivacyDecision:
        if classification is DataClassification.SECRET:
            return ProviderPrivacyDecision(False, "SECRET_DETECTED", "Secrets cannot be sent to a provider.")
        if location is ProviderLocation.CLOUD and not self.cloud_enabled:
            return ProviderPrivacyDecision(False, "PRIVACY_POLICY_BLOCKED", "Cloud AI is disabled.")
        if (
            location is ProviderLocation.CLOUD
            and classification > self.maximum_cloud_classification
        ):
            return ProviderPrivacyDecision(
                False,
                "PRIVACY_POLICY_BLOCKED",
                "Data classification exceeds the cloud privacy policy.",
            )
        return ProviderPrivacyDecision(True, reason="Provider privacy policy allows this request.")
