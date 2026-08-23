"""Load an approved local entrypoint without modifying global sys.path."""

import importlib.util
from pathlib import Path
import re
import sys
from types import ModuleType

from .errors import PluginLoadError
from .models import PluginManifest


def load_plugin_class(root: str | Path, manifest: PluginManifest):
    root_path = Path(root).resolve()
    module_name, class_name = manifest.entrypoint.split(":", 1)
    relative = Path(*module_name.split(".")).with_suffix(".py")
    source = (root_path / relative).resolve()
    try:
        source.relative_to(root_path)
    except ValueError as exc:
        raise PluginLoadError("Plugin entrypoint leaves its isolated directory") from exc
    if not source.is_file():
        raise PluginLoadError(f"Plugin entrypoint does not exist: {relative}")

    safe_id = re.sub(r"[^A-Za-z0-9_]", "_", manifest.plugin_id)
    package_name = f"_jarvis_plugin_{safe_id}"
    package = ModuleType(package_name)
    package.__path__ = [str(root_path)]
    package.__package__ = package_name
    sys.modules[package_name] = package
    qualified_name = f"{package_name}.{module_name}"
    spec = importlib.util.spec_from_file_location(qualified_name, source)
    if spec is None or spec.loader is None:
        sys.modules.pop(package_name, None)
        raise PluginLoadError("Plugin entrypoint could not be resolved")
    module = importlib.util.module_from_spec(spec)
    sys.modules[qualified_name] = module
    try:
        spec.loader.exec_module(module)
        plugin_class = getattr(module, class_name)
    except Exception as exc:
        unload_plugin_modules(package_name)
        raise PluginLoadError(f"Plugin entrypoint failed to load: {type(exc).__name__}: {exc}") from exc
    if not isinstance(plugin_class, type):
        unload_plugin_modules(package_name)
        raise PluginLoadError("Plugin entrypoint target must be a class")
    names = tuple(name for name in sys.modules if name == package_name or name.startswith(package_name + "."))
    return plugin_class, names


def unload_plugin_modules(package_name: str) -> None:
    for name in tuple(sys.modules):
        if name == package_name or name.startswith(package_name + "."):
            sys.modules.pop(name, None)
