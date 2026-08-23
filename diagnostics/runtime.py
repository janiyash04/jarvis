"""Process-wide self-check configured with live managers at startup."""

from pathlib import Path
import threading

from .checks import camera_check, database_check, plugin_check, provider_check, tool_check, voice_check
from .export import DiagnosticExporter
from .service import DiagnosticService, HealthCheck


_ROOT = Path(__file__).resolve().parent.parent
_service: DiagnosticService | None = None
_exporter: DiagnosticExporter | None = None
_lock = threading.RLock()


def configure_diagnostics(*, voice_manager=None, vision_manager=None) -> DiagnosticService:
    global _service, _exporter
    from plugins.runtime import get_plugin_manager
    from providers.runtime import provider_registry
    from tools.priority import priority_registry

    service = DiagnosticService()
    service.register(HealthCheck("provider", "AI Provider", provider_check(provider_registry)))
    service.register(HealthCheck("voice", "Voice", voice_check(voice_manager)))
    service.register(HealthCheck("camera", "Camera", camera_check(vision_manager)))
    service.register(HealthCheck("plugins", "Plugins", plugin_check(get_plugin_manager())))
    service.register(HealthCheck("database", "Memory Database", database_check(_ROOT / "jarvis_memory.db")))
    service.register(HealthCheck("tools", "Tools", tool_check(priority_registry, service.detector)))
    with _lock:
        _service = service
        _exporter = DiagnosticExporter(_ROOT / "diagnostic_exports")
    return service


def get_diagnostic_service() -> DiagnosticService:
    global _service
    if _service is None:
        with _lock:
            if _service is None:
                return configure_diagnostics()
    return _service


def get_diagnostic_exporter() -> DiagnosticExporter:
    global _exporter
    if _exporter is None:
        get_diagnostic_service()
    assert _exporter is not None
    return _exporter
