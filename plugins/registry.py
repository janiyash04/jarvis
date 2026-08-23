"""Safe local plugin discovery, lifecycle, registration, and removal."""

import inspect
import json
import logging
import os
from pathlib import Path
import threading

from performance.decorators import tracked
from security.permissions import PermissionEngine
from tools import ToolRegistry

from .compatibility import check_compatibility
from .errors import (
    ManifestValidationError,
    PluginCompatibilityError,
    PluginLifecycleError,
    PluginLoadError,
    PluginNotFoundError,
    PluginPermissionError,
)
from .lifecycle import LifecycleRunner
from .loader import load_plugin_class, unload_plugin_modules
from .manifest import load_manifest
from .models import (
    DataRetention,
    PluginHealth,
    PluginHealthStatus,
    PluginLifecycleState,
    PluginManifest,
    PluginPermission,
    PluginRecord,
)
from .permissions import maximum_tool_permission, validate_approval
from .sdk.context import PluginContext
from .sdk.event import PluginEventBus, PluginEventHub
from .sdk.settings import PluginSettings
from .sdk.storage import PluginStorage
from .sdk.tool import PluginToolRegistry, PluginToolSpec
from .sdk.widget import PluginWidgetRegistry, WidgetRegistry


JARVIS_VERSION = "1.0.0"


class PluginManager:
    """Owns plugin state while all actual effects remain core-mediated."""

    def __init__(
        self,
        *,
        tool_registry: ToolRegistry,
        storage_root: str | Path,
        installed_roots: tuple[str | Path, ...] = (),
        permission_engine: PermissionEngine | None = None,
        jarvis_version: str = JARVIS_VERSION,
        lifecycle_timeout: float = 3.0,
    ):
        self.tool_registry = tool_registry
        self.storage_root = Path(storage_root).resolve()
        self.installed_roots = tuple(Path(root).resolve() for root in installed_roots)
        self.permission_engine = permission_engine
        self.jarvis_version = jarvis_version
        self.lifecycle = LifecycleRunner(timeout_seconds=lifecycle_timeout)
        self.event_hub = PluginEventHub()
        self.widget_registry = WidgetRegistry()
        self._records: dict[str, PluginRecord] = {}
        self._lock = threading.RLock()
        self._registry_file = self.storage_root / "registry.json"

    @tracked("plugin", operation="discover")
    def discover(self) -> tuple[PluginRecord, ...]:
        discovered: list[PluginRecord] = []
        for root in self.installed_roots:
            if not root.is_dir():
                continue
            for plugin_root in sorted(root.iterdir(), key=lambda path: path.name.lower()):
                if not plugin_root.is_dir() or plugin_root.is_symlink():
                    continue
                manifest_path = plugin_root / "manifest.json"
                if not manifest_path.is_file():
                    continue
                try:
                    manifest = load_manifest(manifest_path)
                except ManifestValidationError:
                    continue
                with self._lock:
                    if manifest.plugin_id in self._records:
                        continue
                    record = PluginRecord(manifest, plugin_root.resolve(), PluginLifecycleState.DISCOVERED)
                    self._records[manifest.plugin_id] = record
                discovered.append(record)
        return tuple(discovered)

    @tracked("plugin", operation="install")
    def install(
        self,
        plugin_root: str | Path,
        *,
        approved_permissions: tuple[PluginPermission | str, ...] = (),
        enable: bool = True,
    ) -> PluginRecord:
        return self._install(
            plugin_root,
            approved_permissions=approved_permissions,
            enable=enable,
            run_install_hook=True,
            persist=True,
        )

    def _install(
        self,
        plugin_root: str | Path,
        *,
        approved_permissions: tuple[PluginPermission | str, ...],
        enable: bool,
        run_install_hook: bool,
        persist: bool,
    ) -> PluginRecord:
        root = Path(plugin_root).resolve()
        manifest = load_manifest(root / "manifest.json")
        record = PluginRecord(manifest, root, PluginLifecycleState.VALIDATING)
        with self._lock:
            previous = self._records.get(manifest.plugin_id)
            if previous is not None and previous.state not in {
                PluginLifecycleState.DISCOVERED,
                PluginLifecycleState.DISABLED,
                PluginLifecycleState.ERROR,
                PluginLifecycleState.INCOMPATIBLE,
            }:
                raise PluginLifecycleError(f"Plugin is already installed: {manifest.plugin_id}")
            self._records[manifest.plugin_id] = record

        compatibility = check_compatibility(manifest, jarvis_version=self.jarvis_version)
        if not compatibility.compatible:
            record.state = PluginLifecycleState.INCOMPATIBLE
            record.last_error = compatibility.reason
            if persist:
                self._save_registry()
            return record
        if manifest.python.dependencies:
            record.state = PluginLifecycleState.INCOMPATIBLE
            record.last_error = "Dependency installation is not permitted by the first local SDK"
            if persist:
                self._save_registry()
            return record

        try:
            normalized_approval = tuple(
                value if isinstance(value, PluginPermission) else PluginPermission(value)
                for value in approved_permissions
            )
            record.approved_permissions = validate_approval(manifest, normalized_approval)
        except (ValueError, PluginPermissionError) as exc:
            record.state = PluginLifecycleState.DISABLED
            record.last_error = str(exc)
            if persist:
                self._save_registry()
            return record

        record.state = PluginLifecycleState.INSTALLING
        try:
            plugin_class, module_names = load_plugin_class(root, manifest)
            instance = plugin_class()
            if getattr(instance, "plugin_id", None) != manifest.plugin_id:
                raise PluginLoadError("Plugin class id does not match manifest id")
            if getattr(instance, "version", None) != manifest.version:
                raise PluginLoadError("Plugin class version does not match manifest version")
            record.instance = instance
            record.module_names = module_names
            record.context = self._build_context(record)
            if run_install_hook:
                self.lifecycle.call(instance, "on_install", record.context)
            record.state = PluginLifecycleState.LOADING
            self.lifecycle.call(instance, "on_load", record.context)
            record.state = PluginLifecycleState.LOADED
            record.health = self.lifecycle.health(instance)
            if record.health.status is PluginHealthStatus.UNHEALTHY:
                raise PluginLifecycleError(record.health.message)
        except Exception as exc:
            self._fail_record(record, exc)
            if persist:
                self._save_registry()
            return record

        record.state = PluginLifecycleState.INSTALLED
        if enable:
            self.enable(manifest.plugin_id, persist=False)
        else:
            record.state = PluginLifecycleState.DISABLED
        if persist:
            self._save_registry()
        return record

    def _build_context(self, record: PluginRecord) -> PluginContext:
        plugin_storage_root = self.storage_root / record.manifest.plugin_id
        data_storage = PluginStorage(plugin_storage_root / "storage")
        settings_storage = PluginStorage(plugin_storage_root / "settings", max_bytes=256_000)
        definitions = getattr(record.instance, "setting_definitions", {})
        if not isinstance(definitions, dict):
            raise PluginLoadError("setting_definitions must be a dictionary")
        logger = logging.LoggerAdapter(
            logging.getLogger(f"jarvis.plugin.{record.manifest.plugin_id}"),
            {"plugin_id": record.manifest.plugin_id},
        )
        return PluginContext(
            plugin_id=record.manifest.plugin_id,
            logger=logger,
            event_bus=PluginEventBus(
                record.manifest.plugin_id,
                self.event_hub,
                declared_events=record.manifest.capabilities.events,
            ),
            tool_registry=PluginToolRegistry(
                record.manifest.plugin_id,
                self.tool_registry,
                declared_tools=record.manifest.capabilities.tools,
                approved_permissions=record.approved_permissions,
            ),
            widget_registry=PluginWidgetRegistry(
                record.manifest.plugin_id,
                record.root,
                self.widget_registry,
                declared_widgets=record.manifest.capabilities.widgets,
                approved_permissions=record.approved_permissions,
            ),
            settings=PluginSettings(settings_storage, definitions),
            storage=data_storage,
            permissions=record.approved_permissions,
        )

    @tracked("plugin", operation="enable")
    def enable(self, plugin_id: str, *, persist: bool = True) -> PluginRecord:
        record = self.get(plugin_id)
        if record.state is PluginLifecycleState.ACTIVE:
            return record
        if record.instance is None or record.context is None:
            raise PluginLifecycleError("Plugin must be approved and loaded before it can be enabled")
        record.state = PluginLifecycleState.ENABLING
        try:
            if self.permission_engine is not None:
                self.permission_engine.grant_plugin(
                    f"plugin:{plugin_id}",
                    maximum_tool_permission(record.approved_permissions),
                )
            for _, member in inspect.getmembers(record.instance):
                if isinstance(getattr(member, "__jarvis_plugin_tool__", None), PluginToolSpec):
                    record.context.tool_registry.register(member)
                if getattr(member, "__jarvis_plugin_event__", None) is not None:
                    record.context.event_bus.register(member)
            self.lifecycle.call(record.instance, "on_enable", record.context)
            record.health = self.lifecycle.health(record.instance)
            if record.health.status is PluginHealthStatus.UNHEALTHY:
                raise PluginLifecycleError(record.health.message)
            record.state = PluginLifecycleState.ACTIVE
            record.last_error = None
        except Exception as exc:
            self._remove_registrations(record)
            self._revoke(record)
            self._fail_record(record, exc, unload=False)
        if persist:
            self._save_registry()
        return record

    def disable(self, plugin_id: str, *, persist: bool = True) -> PluginRecord:
        record = self.get(plugin_id)
        if record.state is PluginLifecycleState.DISABLED:
            return record
        record.state = PluginLifecycleState.DISABLING
        hook_error = None
        try:
            if record.instance is not None:
                self.lifecycle.call(record.instance, "on_disable", record.context)
        except PluginLifecycleError as exc:
            hook_error = str(exc)
        finally:
            self._remove_registrations(record)
            self._revoke(record)
        if hook_error:
            record.state = PluginLifecycleState.ERROR
            record.health = PluginHealth(PluginHealthStatus.UNHEALTHY, hook_error)
            record.last_error = hook_error
        else:
            record.state = PluginLifecycleState.DISABLED
            record.last_error = None
        if persist:
            self._save_registry()
        return record

    def uninstall(
        self,
        plugin_id: str,
        *,
        data_retention: DataRetention = DataRetention.KEEP_DATA,
    ) -> bool:
        record = self.get(plugin_id)
        if record.state is PluginLifecycleState.ACTIVE:
            self.disable(plugin_id, persist=False)
        record.state = PluginLifecycleState.UNINSTALLING
        try:
            if record.instance is not None:
                self.lifecycle.call(record.instance, "on_uninstall", record.context)
        except PluginLifecycleError as exc:
            record.last_error = str(exc)
        finally:
            self._remove_registrations(record)
            self._revoke(record)
        if data_retention is DataRetention.DELETE_DATA and record.context is not None:
            record.context.settings.clear()
            record.context.storage.clear()
        if record.module_names:
            package_name = record.module_names[0].split(".")[0]
            unload_plugin_modules(package_name)
        record.state = PluginLifecycleState.REMOVED
        with self._lock:
            self._records.pop(plugin_id, None)
        self._save_registry()
        return True

    def health_check(self, plugin_id: str) -> PluginHealth:
        record = self.get(plugin_id)
        if record.instance is None:
            return record.health
        record.health = self.lifecycle.health(record.instance)
        if record.health.status is PluginHealthStatus.UNHEALTHY and record.state is PluginLifecycleState.ACTIVE:
            self._remove_registrations(record)
            self._revoke(record)
            record.state = PluginLifecycleState.ERROR
        self._save_registry()
        return record.health

    def restore(self) -> tuple[PluginRecord, ...]:
        if not self._registry_file.is_file():
            return ()
        try:
            payload = json.loads(self._registry_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return ()
        restored = []
        for plugin_id, saved in payload.items() if isinstance(payload, dict) else ():
            if not isinstance(saved, dict):
                continue
            root = saved.get("root")
            permissions = saved.get("approved_permissions", [])
            enabled = bool(saved.get("enabled", False))
            if not isinstance(root, str) or not isinstance(permissions, list):
                continue
            try:
                record = self._install(
                    root,
                    approved_permissions=tuple(permissions),
                    enable=enabled,
                    run_install_hook=False,
                    persist=False,
                )
            except Exception:
                continue
            if record.manifest.plugin_id == plugin_id:
                restored.append(record)
        self._save_registry()
        return tuple(restored)

    def get(self, plugin_id: str) -> PluginRecord:
        with self._lock:
            record = self._records.get(plugin_id)
        if record is None:
            raise PluginNotFoundError(plugin_id)
        return record

    def list_plugins(self) -> tuple[PluginRecord, ...]:
        with self._lock:
            return tuple(self._records[key] for key in sorted(self._records))

    def _remove_registrations(self, record: PluginRecord) -> None:
        if record.context is None:
            return
        record.context.tool_registry.unregister_all()
        record.context.event_bus.unregister_all()
        record.context.widget_registry.unregister_all()

    def _revoke(self, record: PluginRecord) -> None:
        if self.permission_engine is not None:
            self.permission_engine.revoke_plugin(f"plugin:{record.manifest.plugin_id}")

    def _fail_record(self, record: PluginRecord, error: Exception, *, unload: bool = True) -> None:
        record.state = PluginLifecycleState.ERROR
        record.last_error = f"{type(error).__name__}: {error}"
        record.health = PluginHealth(PluginHealthStatus.UNHEALTHY, record.last_error)
        if unload and record.module_names:
            package_name = record.module_names[0].split(".")[0]
            unload_plugin_modules(package_name)

    def _save_registry(self) -> None:
        self.storage_root.mkdir(parents=True, exist_ok=True)
        with self._lock:
            payload = {
                plugin_id: {
                    "root": str(record.root),
                    "approved_permissions": sorted(
                        permission.value for permission in record.approved_permissions
                    ),
                    "enabled": record.state is PluginLifecycleState.ACTIVE,
                }
                for plugin_id, record in self._records.items()
                if record.state not in {PluginLifecycleState.DISCOVERED, PluginLifecycleState.REMOVED}
            }
        temporary = self._registry_file.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(temporary, self._registry_file)
