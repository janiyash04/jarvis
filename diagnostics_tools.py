"""User-facing JARVIS self-check and confirmed local export tools."""

import dashboard_bridge
from diagnostics.runtime import get_diagnostic_exporter, get_diagnostic_service


def run_jarvis_self_check() -> str:
    """Runs a read-only JARVIS subsystem self-check and explains why any AI
    provider, voice, camera, plugin, memory database, or tool is unavailable.
    """
    service = get_diagnostic_service()
    report = service.run_all()
    dashboard_bridge.open_widget("diagnostics")
    return service.explain(report)


def export_diagnostic_report() -> str:
    """Exports the latest secret-redacted JARVIS self-check to the fixed local
    diagnostic_exports folder. Always asks the user for confirmation first.
    """
    import voice

    if not voice.confirm("Export a redacted JARVIS diagnostic report to the local diagnostic_exports folder?"):
        return "Diagnostic export was not confirmed. Nothing was written."
    service = get_diagnostic_service()
    report = service.last_report or service.run_all()
    destination = get_diagnostic_exporter().export(report)
    return f"Exported the redacted diagnostic report as {destination.name}."
