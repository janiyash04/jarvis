import json
from pathlib import Path
import tempfile
import textwrap
import unittest

from core import ResultStatus
from plugins import (
    DataRetention,
    ManifestValidationError,
    PluginHealthStatus,
    PluginLifecycleState,
    PluginManager,
    PluginPermission,
    load_manifest,
)
from security import ConfirmationManager, PermissionEngine
from tools import ToolNotFoundError, ToolRegistry


EXAMPLE_ROOT = Path(__file__).resolve().parent.parent / "plugins" / "installed" / "example_plugin"


class PluginSdkTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.confirmations = ConfirmationManager()
        self.permissions = PermissionEngine(self.confirmations)
        self.tools = ToolRegistry(permission_authorizer=self.permissions.authorize)
        self.manager = PluginManager(
            tool_registry=self.tools,
            permission_engine=self.permissions,
            storage_root=self.root / "storage",
            installed_roots=(self.root / "installed",),
            lifecycle_timeout=0.5,
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def make_plugin(
        self,
        plugin_id: str,
        code: str,
        *,
        name: str | None = None,
        permissions: tuple[str, ...] = (),
        tools: tuple[str, ...] = (),
        widgets: tuple[str, ...] = (),
        events: tuple[str, ...] = (),
        dependencies: tuple[str, ...] = (),
        minimum_jarvis: str = "1.0.0",
    ) -> Path:
        plugin_root = self.root / "installed" / (name or plugin_id.replace(".", "_"))
        plugin_root.mkdir(parents=True, exist_ok=True)
        manifest = {
            "schema_version": 1,
            "id": plugin_id,
            "name": name or plugin_id,
            "version": "1.0.0",
            "description": "Test plugin",
            "author": "Tests",
            "entrypoint": "plugin:TestPlugin",
            "jarvis": {"minimum_version": minimum_jarvis, "maximum_version": None},
            "python": {"minimum_version": "3.10", "dependencies": list(dependencies)},
            "permissions": list(permissions),
            "capabilities": {
                "tools": list(tools),
                "widgets": list(widgets),
                "events": list(events),
                "background_services": [],
            },
            "settings_schema": None,
        }
        (plugin_root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (plugin_root / "plugin.py").write_text(textwrap.dedent(code), encoding="utf-8")
        return plugin_root

    def test_example_manifest_is_valid_and_discoverable_without_execution(self):
        manifest = load_manifest(EXAMPLE_ROOT / "manifest.json")
        manager = PluginManager(
            tool_registry=self.tools,
            permission_engine=self.permissions,
            storage_root=self.root / "other-storage",
            installed_roots=(EXAMPLE_ROOT.parent,),
        )

        discovered = manager.discover()

        self.assertEqual(manifest.plugin_id, "com.example.hello")
        self.assertEqual(discovered[0].state, PluginLifecycleState.DISCOVERED)
        with self.assertRaises(ToolNotFoundError):
            self.tools.metadata("hello.say_hello")

    def test_invalid_manifest_is_rejected_before_code_load(self):
        root = self.root / "invalid"
        root.mkdir()
        (root / "manifest.json").write_text('{"schema_version": 1}', encoding="utf-8")

        with self.assertRaises(ManifestValidationError):
            self.manager.install(root)

    def test_incompatible_version_and_dependencies_do_not_load(self):
        code = """
            raise RuntimeError('must not import')
            class TestPlugin: pass
        """
        newer = self.make_plugin("com.test.newer", code, minimum_jarvis="9.0.0")
        dependency = self.make_plugin(
            "com.test.dependency", code, dependencies=("requests==99.0.0",)
        )

        newer_record = self.manager.install(newer)
        dependency_record = self.manager.install(dependency)

        self.assertEqual(newer_record.state, PluginLifecycleState.INCOMPATIBLE)
        self.assertEqual(dependency_record.state, PluginLifecycleState.INCOMPATIBLE)

    def test_example_installs_enables_and_returns_structured_result(self):
        record = self.manager.install(EXAMPLE_ROOT)

        result = self.tools.execute("hello.say_hello", name="Ada")

        self.assertEqual(record.state, PluginLifecycleState.ACTIVE)
        self.assertEqual(result.status, ResultStatus.SUCCESS)
        self.assertEqual(result.message, "Hello, Ada.")
        self.assertEqual(result.owner, "plugin:com.example.hello")
        self.assertTrue(result.verification.verified)

    def test_permission_denial_keeps_plugin_disabled_and_does_not_import_code(self):
        root = self.make_plugin(
            "com.test.permission",
            "raise RuntimeError('permission gate failed')",
            permissions=("FILE_READ",),
        )

        record = self.manager.install(root, approved_permissions=())

        self.assertEqual(record.state, PluginLifecycleState.DISABLED)
        self.assertIn("FILE_READ", record.last_error)
        self.assertIsNone(record.instance)

    def test_approved_granular_permission_reaches_core_boundary(self):
        root = self.make_plugin(
            "com.test.reader",
            """
            from plugins.sdk import JarvisPlugin, plugin_tool
            class TestPlugin(JarvisPlugin):
                plugin_id = 'com.test.reader'
                version = '1.0.0'
                @plugin_tool(name='reader.read', description='Reads test data',
                             permission_level='SENSITIVE',
                             required_permissions=('FILE_READ',))
                def read(self):
                    return {'status': 'success', 'message': 'read', 'data': {'ok': True}}
            """,
            permissions=("FILE_READ",),
            tools=("reader.read",),
        )

        record = self.manager.install(root, approved_permissions=(PluginPermission.FILE_READ,))
        result = self.tools.execute("reader.read")
        self.manager.disable(record.manifest.plugin_id)

        self.assertEqual(result.status, ResultStatus.SUCCESS)
        self.assertEqual(record.state, PluginLifecycleState.DISABLED)
        with self.assertRaises(ToolNotFoundError):
            self.tools.metadata("reader.read")
        decision = self.permissions.request_plugin_update("plugin:com.test.reader", result.permission)
        self.assertFalse(decision.allowed)

    def test_tool_collision_marks_only_second_plugin_unhealthy(self):
        template = """
            from plugins.sdk import JarvisPlugin, plugin_tool
            class TestPlugin(JarvisPlugin):
                plugin_id = '{plugin_id}'
                version = '1.0.0'
                @plugin_tool(name='shared.tool', description='Shared test tool')
                def tool(self):
                    return {{'status': 'success', 'message': '{plugin_id}', 'data': {{}}}}
        """
        first = self.make_plugin(
            "com.test.first", template.format(plugin_id="com.test.first"), tools=("shared.tool",)
        )
        second = self.make_plugin(
            "com.test.second", template.format(plugin_id="com.test.second"), tools=("shared.tool",)
        )

        first_record = self.manager.install(first)
        second_record = self.manager.install(second)

        self.assertEqual(first_record.state, PluginLifecycleState.ACTIVE)
        self.assertEqual(second_record.state, PluginLifecycleState.ERROR)
        self.assertEqual(self.tools.execute("shared.tool").message, "com.test.first")

    def test_event_failure_is_isolated_and_other_handler_still_runs(self):
        failing = self.make_plugin(
            "com.test.eventbad",
            """
            from plugins.sdk import JarvisPlugin, subscribe
            class TestPlugin(JarvisPlugin):
                plugin_id = 'com.test.eventbad'
                version = '1.0.0'
                @subscribe('VoiceSessionOpened')
                def handle(self, event):
                    raise RuntimeError('boom')
            """,
            events=("VoiceSessionOpened",),
        )
        working = self.make_plugin(
            "com.test.eventgood",
            """
            from plugins.sdk import JarvisPlugin, subscribe
            class TestPlugin(JarvisPlugin):
                plugin_id = 'com.test.eventgood'
                version = '1.0.0'
                async def on_load(self, context): self.context = context
                @subscribe('VoiceSessionOpened')
                def handle(self, event): self.context.storage.set('seen', event['id'])
            """,
            events=("VoiceSessionOpened",),
        )
        self.manager.install(failing)
        good_record = self.manager.install(working)

        deliveries = self.manager.event_hub.publish("VoiceSessionOpened", {"id": "s1"})

        self.assertEqual([delivery.succeeded for delivery in deliveries], [False, True])
        self.assertEqual(good_record.context.storage.get("seen"), "s1")

    def test_widget_is_declarative_scoped_and_removed_on_disable(self):
        root = self.make_plugin(
            "com.test.widget",
            """
            from plugins.sdk import JarvisPlugin, WidgetDefinition
            class TestPlugin(JarvisPlugin):
                plugin_id = 'com.test.widget'
                version = '1.0.0'
                async def on_enable(self, context):
                    context.widget_registry.register(WidgetDefinition(
                        'test.panel', 'Panel', (300, 200), (100, 100), (800, 600),
                        {'type': 'object'}, 'widget.html'))
            """,
            permissions=("WIDGET",),
            widgets=("test.panel",),
        )
        (root / "widget.html").write_text("<div>Safe local widget</div>", encoding="utf-8")

        record = self.manager.install(root, approved_permissions=("WIDGET",))
        before = self.manager.widget_registry.list_widgets()
        self.manager.disable(record.manifest.plugin_id)

        self.assertEqual(before[0].widget_type, "test.panel")
        self.assertEqual(self.manager.widget_registry.list_widgets(), ())

    def test_settings_validate_persist_and_reject_plaintext_secret(self):
        root = self.make_plugin(
            "com.test.settings",
            """
            from plugins.sdk import JarvisPlugin, SettingDefinition
            class TestPlugin(JarvisPlugin):
                plugin_id = 'com.test.settings'
                version = '1.0.0'
                setting_definitions = {
                    'color': SettingDefinition(str, 'blue', 'Panel color'),
                    'credential': SettingDefinition(str, '', 'Never plaintext', sensitive=True),
                }
            """,
        )
        record = self.manager.install(root)

        record.context.settings.set("color", "green")

        self.assertEqual(record.context.settings.get("color"), "green")
        with self.assertRaises(ValueError):
            record.context.settings.set("credential", "api_key=supersecret12345")

    def test_storage_is_isolated_between_plugin_ids(self):
        code = """
            from plugins.sdk import JarvisPlugin
            class TestPlugin(JarvisPlugin):
                plugin_id = '{plugin_id}'
                version = '1.0.0'
        """
        first = self.make_plugin("com.test.storeone", code.format(plugin_id="com.test.storeone"))
        second = self.make_plugin("com.test.storetwo", code.format(plugin_id="com.test.storetwo"))
        first_record = self.manager.install(first)
        second_record = self.manager.install(second)

        first_record.context.storage.set("value", "one")
        second_record.context.storage.set("value", "two")

        self.assertEqual(first_record.context.storage.get("value"), "one")
        self.assertEqual(second_record.context.storage.get("value"), "two")

    def test_invalid_plugin_health_prevents_capability_activation(self):
        root = self.make_plugin(
            "com.test.unhealthy",
            """
            from plugins.sdk import JarvisPlugin, plugin_tool
            from plugins.models import PluginHealth, PluginHealthStatus
            class TestPlugin(JarvisPlugin):
                plugin_id = 'com.test.unhealthy'
                version = '1.0.0'
                async def health_check(self):
                    return PluginHealth(PluginHealthStatus.UNHEALTHY, 'dependency unavailable')
                @plugin_tool(name='unhealthy.tool', description='Never active')
                def tool(self): return {'status': 'success', 'message': 'bad', 'data': {}}
            """,
            tools=("unhealthy.tool",),
        )

        record = self.manager.install(root)

        self.assertEqual(record.state, PluginLifecycleState.ERROR)
        self.assertEqual(record.health.status, PluginHealthStatus.UNHEALTHY)
        with self.assertRaises(ToolNotFoundError):
            self.tools.metadata("unhealthy.tool")

    def test_enable_crash_rolls_back_registrations_and_core_survives(self):
        root = self.make_plugin(
            "com.test.crash",
            """
            from plugins.sdk import JarvisPlugin, plugin_tool
            class TestPlugin(JarvisPlugin):
                plugin_id = 'com.test.crash'
                version = '1.0.0'
                async def on_enable(self, context): raise RuntimeError('broken enable')
                @plugin_tool(name='crash.tool', description='Rolled back')
                def tool(self): return {'status': 'success', 'message': 'bad', 'data': {}}
            """,
            tools=("crash.tool",),
        )

        record = self.manager.install(root)

        self.assertEqual(record.state, PluginLifecycleState.ERROR)
        with self.assertRaises(ToolNotFoundError):
            self.tools.metadata("crash.tool")
        self.assertEqual(self.tools.list_tools(), ())

    def test_hanging_lifecycle_hook_times_out_without_blocking_manager(self):
        manager = PluginManager(
            tool_registry=self.tools,
            permission_engine=self.permissions,
            storage_root=self.root / "timeout-storage",
            lifecycle_timeout=0.02,
        )
        root = self.make_plugin(
            "com.test.timeout",
            """
            import time
            from plugins.sdk import JarvisPlugin
            class TestPlugin(JarvisPlugin):
                plugin_id = 'com.test.timeout'
                version = '1.0.0'
                def on_load(self, context): time.sleep(0.2)
            """,
        )

        record = manager.install(root)

        self.assertEqual(record.state, PluginLifecycleState.ERROR)
        self.assertIn("timed out", record.last_error)

    def test_disable_and_uninstall_remove_every_registration_but_keep_code(self):
        record = self.manager.install(EXAMPLE_ROOT)
        self.manager.disable(record.manifest.plugin_id)
        self.assertEqual(record.state, PluginLifecycleState.DISABLED)

        removed = self.manager.uninstall(
            record.manifest.plugin_id,
            data_retention=DataRetention.KEEP_DATA,
        )

        self.assertTrue(removed)
        self.assertEqual(self.manager.list_plugins(), ())
        self.assertTrue(EXAMPLE_ROOT.is_dir())
        with self.assertRaises(ToolNotFoundError):
            self.tools.metadata("hello.say_hello")

    def test_enabled_state_and_approval_restore_without_reinstall_hook(self):
        first = self.manager.install(EXAMPLE_ROOT)
        self.assertEqual(first.state, PluginLifecycleState.ACTIVE)
        new_permissions = PermissionEngine(ConfirmationManager())
        new_tools = ToolRegistry(permission_authorizer=new_permissions.authorize)
        restored_manager = PluginManager(
            tool_registry=new_tools,
            permission_engine=new_permissions,
            storage_root=self.root / "storage",
        )

        restored = restored_manager.restore()

        self.assertEqual(restored[0].state, PluginLifecycleState.ACTIVE)
        self.assertEqual(new_tools.execute("hello.say_hello", name="Grace").message, "Hello, Grace.")


if __name__ == "__main__":
    unittest.main()
