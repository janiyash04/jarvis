"""Strict declarative manifest loading; no plugin code executes here."""

import json
from pathlib import Path
import re

from .errors import ManifestValidationError
from .models import (
    JarvisCompatibility,
    PluginCapabilities,
    PluginManifest,
    PluginPermission,
    PythonCompatibility,
)


_PLUGIN_ID = re.compile(r"^[a-z0-9]+(?:[._-][a-z0-9]+){2,}$")
_VERSION = re.compile(r"^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$")
_ENTRYPOINT = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*:[A-Za-z_][A-Za-z0-9_]*$")
_CAPABILITY = re.compile(r"^[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)+$")
_MAX_MANIFEST_BYTES = 256 * 1024


def _required_string(data: dict[str, object], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ManifestValidationError(f"Manifest field '{key}' must be a non-empty string")
    return value.strip()


def _string_list(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
        raise ManifestValidationError(f"Manifest field '{field}' must be a string list")
    if len(value) != len(set(value)):
        raise ManifestValidationError(f"Manifest field '{field}' contains duplicates")
    return tuple(value)


def parse_manifest(data: object) -> PluginManifest:
    if not isinstance(data, dict):
        raise ManifestValidationError("Manifest root must be a JSON object")
    if data.get("schema_version") != 1:
        raise ManifestValidationError("Only plugin manifest schema_version 1 is supported")

    plugin_id = _required_string(data, "id").lower()
    if not _PLUGIN_ID.fullmatch(plugin_id):
        raise ManifestValidationError("Plugin id must be a stable reverse-domain style identifier")
    version = _required_string(data, "version")
    if not _VERSION.fullmatch(version):
        raise ManifestValidationError("Plugin version must use semantic versioning")
    entrypoint = _required_string(data, "entrypoint")
    if not _ENTRYPOINT.fullmatch(entrypoint):
        raise ManifestValidationError("Entrypoint must use the safe module:Class form")

    jarvis_data = data.get("jarvis")
    python_data = data.get("python")
    capabilities_data = data.get("capabilities")
    if not isinstance(jarvis_data, dict):
        raise ManifestValidationError("Manifest field 'jarvis' must be an object")
    if not isinstance(python_data, dict):
        raise ManifestValidationError("Manifest field 'python' must be an object")
    if not isinstance(capabilities_data, dict):
        raise ManifestValidationError("Manifest field 'capabilities' must be an object")

    minimum_jarvis = _required_string(jarvis_data, "minimum_version")
    maximum_jarvis = jarvis_data.get("maximum_version")
    if maximum_jarvis is not None and (not isinstance(maximum_jarvis, str) or not maximum_jarvis):
        raise ManifestValidationError("jarvis.maximum_version must be a version or null")
    if not _VERSION.fullmatch(minimum_jarvis) or (
        maximum_jarvis is not None and not _VERSION.fullmatch(maximum_jarvis)
    ):
        raise ManifestValidationError("JARVIS compatibility values must use semantic versions")

    minimum_python = _required_string(python_data, "minimum_version")
    if not re.fullmatch(r"\d+\.\d+(?:\.\d+)?", minimum_python):
        raise ManifestValidationError("python.minimum_version must look like 3.12")
    dependencies = _string_list(python_data.get("dependencies", []), "python.dependencies")

    raw_permissions = _string_list(data.get("permissions"), "permissions")
    try:
        permissions = tuple(PluginPermission(value) for value in raw_permissions)
    except ValueError as exc:
        raise ManifestValidationError(f"Unknown plugin permission: {exc}") from exc

    capabilities = PluginCapabilities(
        tools=_string_list(capabilities_data.get("tools", []), "capabilities.tools"),
        widgets=_string_list(capabilities_data.get("widgets", []), "capabilities.widgets"),
        events=_string_list(capabilities_data.get("events", []), "capabilities.events"),
        background_services=_string_list(
            capabilities_data.get("background_services", []),
            "capabilities.background_services",
        ),
    )
    for capability in capabilities.tools + capabilities.widgets:
        if not _CAPABILITY.fullmatch(capability):
            raise ManifestValidationError(
                f"Plugin tool/widget capability must be namespaced: {capability}"
            )

    settings_schema = data.get("settings_schema")
    if settings_schema is not None:
        if not isinstance(settings_schema, str) or not settings_schema:
            raise ManifestValidationError("settings_schema must be a relative path or null")
        schema_path = Path(settings_schema)
        if schema_path.is_absolute() or ".." in schema_path.parts:
            raise ManifestValidationError("settings_schema cannot leave the plugin directory")

    return PluginManifest(
        schema_version=1,
        plugin_id=plugin_id,
        name=_required_string(data, "name"),
        version=version,
        description=_required_string(data, "description"),
        author=_required_string(data, "author"),
        entrypoint=entrypoint,
        jarvis=JarvisCompatibility(minimum_jarvis, maximum_jarvis),
        python=PythonCompatibility(minimum_python, dependencies),
        permissions=permissions,
        capabilities=capabilities,
        settings_schema=settings_schema,
    )


def load_manifest(path: str | Path) -> PluginManifest:
    manifest_path = Path(path)
    if manifest_path.name != "manifest.json" or not manifest_path.is_file():
        raise ManifestValidationError("A plugin must contain a regular manifest.json file")
    if manifest_path.stat().st_size > _MAX_MANIFEST_BYTES:
        raise ManifestValidationError("Plugin manifest exceeds the size limit")
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ManifestValidationError(f"Plugin manifest could not be read: {exc}") from exc
    return parse_manifest(data)
