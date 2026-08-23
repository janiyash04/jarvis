"""Plugin-specific exceptions with stable failure categories."""


class PluginError(RuntimeError):
    pass


class ManifestValidationError(PluginError):
    pass


class PluginCompatibilityError(PluginError):
    pass


class PluginPermissionError(PluginError):
    pass


class PluginLoadError(PluginError):
    pass


class PluginLifecycleError(PluginError):
    pass


class PluginNotFoundError(PluginError):
    pass
