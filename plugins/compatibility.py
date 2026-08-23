"""Dependency-free JARVIS and Python compatibility checks."""

import re
import sys

from .models import CompatibilityResult, PluginManifest


def _version(value: str) -> tuple[int, int, int]:
    match = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?", value)
    if match is None:
        raise ValueError(f"Invalid version: {value}")
    return tuple(int(part or 0) for part in match.groups())


def check_compatibility(
    manifest: PluginManifest,
    *,
    jarvis_version: str,
    python_version: tuple[int, int, int] | None = None,
) -> CompatibilityResult:
    current = _version(jarvis_version)
    if current < _version(manifest.jarvis.minimum_version):
        return CompatibilityResult(False, "Plugin requires a newer JARVIS version")
    if manifest.jarvis.maximum_version and current > _version(manifest.jarvis.maximum_version):
        return CompatibilityResult(False, "Plugin does not support this JARVIS version")
    running_python = python_version or sys.version_info[:3]
    if running_python < _version(manifest.python.minimum_version):
        return CompatibilityResult(False, "Plugin requires a newer Python version")
    return CompatibilityResult(True, "Compatible")
