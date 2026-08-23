"""Permission and plugin-escalation enforcement."""

from dataclasses import dataclass
import threading

from tools.models import PermissionLevel, ToolMetadata

from .confirmations import ConfirmationManager


_RANK = {
    PermissionLevel.SAFE: 0,
    PermissionLevel.SENSITIVE: 1,
    PermissionLevel.DESTRUCTIVE: 2,
    PermissionLevel.EXTERNAL: 3,
    PermissionLevel.ADMINISTRATIVE: 4,
}


@dataclass(frozen=True)
class PermissionDecision:
    allowed: bool
    error_code: str | None = None
    reason: str = ""


class PermissionEngine:
    def __init__(
        self,
        confirmations: ConfirmationManager,
        *,
        automatically_allowed: set[PermissionLevel] | None = None,
    ) -> None:
        self._confirmations = confirmations
        self._automatically_allowed = (
            {
                PermissionLevel.SAFE,
                PermissionLevel.SENSITIVE,
            }
            if automatically_allowed is None
            else set(automatically_allowed)
        )
        self._plugin_grants: dict[str, PermissionLevel] = {}
        self._lock = threading.RLock()

    def grant_plugin(self, owner: str, maximum: PermissionLevel) -> None:
        if not owner.startswith("plugin:"):
            raise ValueError("Plugin owners must use the plugin:<name> form")
        with self._lock:
            self._plugin_grants[owner] = maximum

    def revoke_plugin(self, owner: str) -> bool:
        """Immediately removes a disabled/uninstalled plugin's execution grant."""
        if not owner.startswith("plugin:"):
            raise ValueError("Plugin owners must use the plugin:<name> form")
        with self._lock:
            return self._plugin_grants.pop(owner, None) is not None

    def request_plugin_update(
        self,
        owner: str,
        requested: PermissionLevel,
    ) -> PermissionDecision:
        with self._lock:
            granted = self._plugin_grants.get(owner)
        if granted is None or _RANK[requested] > _RANK[granted]:
            return PermissionDecision(
                False,
                "PLUGIN_PERMISSION_DENIED",
                "Plugin permission increase requires explicit approval.",
            )
        return PermissionDecision(True, reason="Plugin permission remains within its grant.")

    def authorize(
        self,
        metadata: ToolMetadata,
        arguments: dict[str, object],
        confirmation_token: object | None,
    ) -> PermissionDecision:
        if metadata.owner.startswith("plugin:"):
            plugin_decision = self.request_plugin_update(metadata.owner, metadata.permission)
            if not plugin_decision.allowed:
                return plugin_decision

        requires_confirmation = (
            metadata.requires_confirmation
            or metadata.destructive
            or metadata.permission
            in {
                PermissionLevel.DESTRUCTIVE,
                PermissionLevel.EXTERNAL,
                PermissionLevel.ADMINISTRATIVE,
            }
        )
        if not requires_confirmation and metadata.permission in self._automatically_allowed:
            return PermissionDecision(True, reason="Permission policy allows this tool.")
        if not requires_confirmation:
            return PermissionDecision(False, "PERMISSION_DENIED", "Permission is disabled by policy.")

        target = self.target_for(arguments)
        decision = self._confirmations.consume(
            confirmation_token,
            action=metadata.name,
            target=target,
            arguments=arguments,
        )
        return PermissionDecision(decision.allowed, decision.error_code, decision.reason)

    @staticmethod
    def target_for(arguments: dict[str, object]) -> str:
        for key in ("path", "recipient", "url", "app_name", "command", "target"):
            if key in arguments:
                return str(arguments[key])
        return "<none>"
