"""Map granular plugin grants onto the core execution permission boundary."""

from collections.abc import Collection

from tools import PermissionLevel

from .errors import PluginPermissionError
from .models import PluginManifest, PluginPermission


_LEVEL_RANK = {
    PermissionLevel.SAFE: 0,
    PermissionLevel.SENSITIVE: 1,
    PermissionLevel.DESTRUCTIVE: 2,
    PermissionLevel.EXTERNAL: 3,
    PermissionLevel.ADMINISTRATIVE: 4,
}

_GRANT_LEVEL = {
    PluginPermission.NETWORK: PermissionLevel.EXTERNAL,
    PluginPermission.EXTERNAL_SERVICE: PermissionLevel.EXTERNAL,
    PluginPermission.FILE_READ: PermissionLevel.SENSITIVE,
    PluginPermission.FILE_WRITE: PermissionLevel.DESTRUCTIVE,
    PluginPermission.CLIPBOARD_READ: PermissionLevel.SENSITIVE,
    PluginPermission.CLIPBOARD_WRITE: PermissionLevel.SENSITIVE,
    PluginPermission.CAMERA: PermissionLevel.SENSITIVE,
    PluginPermission.MICROPHONE: PermissionLevel.SENSITIVE,
    PluginPermission.SCREEN_CAPTURE: PermissionLevel.SENSITIVE,
    PluginPermission.NOTIFICATIONS: PermissionLevel.SENSITIVE,
    PluginPermission.MEDIA_CONTROL: PermissionLevel.EXTERNAL,
    PluginPermission.WINDOW_CONTROL: PermissionLevel.DESTRUCTIVE,
    PluginPermission.MOUSE_CONTROL: PermissionLevel.DESTRUCTIVE,
    PluginPermission.KEYBOARD_CONTROL: PermissionLevel.DESTRUCTIVE,
    PluginPermission.MEMORY_READ: PermissionLevel.SENSITIVE,
    PluginPermission.MEMORY_WRITE_CANDIDATE: PermissionLevel.SENSITIVE,
    PluginPermission.BACKGROUND_SERVICE: PermissionLevel.SENSITIVE,
    PluginPermission.WIDGET: PermissionLevel.SAFE,
    PluginPermission.AI_PROVIDER: PermissionLevel.EXTERNAL,
    PluginPermission.ADMINISTRATIVE: PermissionLevel.ADMINISTRATIVE,
}


def validate_approval(
    manifest: PluginManifest,
    approved: Collection[PluginPermission],
) -> frozenset[PluginPermission]:
    approved_set = frozenset(approved)
    undeclared = approved_set.difference(manifest.permissions)
    if undeclared:
        raise PluginPermissionError("Approval contains permissions the plugin did not request")
    missing = set(manifest.permissions).difference(approved_set)
    if missing:
        names = ", ".join(sorted(permission.value for permission in missing))
        raise PluginPermissionError(f"Explicit approval is required for: {names}")
    return approved_set


def maximum_tool_permission(grants: Collection[PluginPermission]) -> PermissionLevel:
    levels = [PermissionLevel.SAFE, *(_GRANT_LEVEL[grant] for grant in grants)]
    return max(levels, key=_LEVEL_RANK.__getitem__)


def ensure_tool_permission(
    requested: PermissionLevel,
    grants: Collection[PluginPermission],
) -> None:
    maximum = maximum_tool_permission(grants)
    if _LEVEL_RANK[requested] > _LEVEL_RANK[maximum]:
        raise PluginPermissionError(
            f"Plugin tool permission {requested.value} exceeds its approved grant"
        )
