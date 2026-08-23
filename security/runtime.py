"""Shared security services used by compatibility adapters."""

from .audit import AuditLog
from .confirmations import ConfirmationManager
from .emergency_stop import EmergencyStopController
from .permissions import PermissionEngine
from .privacy import ProviderPrivacyPolicy


confirmation_manager = ConfirmationManager()
permission_engine = PermissionEngine(confirmation_manager)
audit_log = AuditLog()
emergency_stop = EmergencyStopController()
provider_privacy = ProviderPrivacyPolicy()
