"""Minimal safe plugin used by the SDK acceptance tests."""

from plugins.sdk import JarvisPlugin, plugin_tool


class ExamplePlugin(JarvisPlugin):
    plugin_id = "com.example.hello"
    version = "1.0.0"

    @plugin_tool(
        name="hello.say_hello",
        description="Returns a friendly greeting.",
        permission_level="SAFE",
        confirmation_required=False,
        verification="not_applicable",
    )
    async def say_hello(self, name: str) -> dict[str, object]:
        return {
            "status": "success",
            "message": f"Hello, {name}.",
            "data": {"name": name},
        }
