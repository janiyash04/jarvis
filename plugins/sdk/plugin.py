"""Base plugin interface and safe default lifecycle hooks."""

from plugins.models import PluginHealth, PluginHealthStatus


class JarvisPlugin:
    plugin_id = ""
    version = "0.0.0"

    async def on_install(self, context) -> None:
        pass

    async def on_load(self, context) -> None:
        pass

    async def on_enable(self, context) -> None:
        pass

    async def on_disable(self, context) -> None:
        pass

    async def on_uninstall(self, context) -> None:
        pass

    async def health_check(self) -> PluginHealth:
        return PluginHealth(PluginHealthStatus.HEALTHY, "Plugin is healthy")
