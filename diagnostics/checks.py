"""Read-only health-check adapters for core JARVIS subsystems."""

from pathlib import Path
import sqlite3

from core import ResultStatus

from .failure_detector import RepeatedFailureDetector
from .models import HealthCheckResult, HealthStatus


def provider_check(registry):
    def run():
        providers = registry.list()
        if not providers:
            return HealthCheckResult("provider", "AI Provider", HealthStatus.UNAVAILABLE, "No AI provider is registered.", remediation=("Configure at least one provider.",))
        states = []
        for provider in providers:
            try:
                healthy, reason = provider.health()
            except Exception as exc:
                healthy, reason = False, f"{type(exc).__name__} during provider health check"
            states.append({"provider": provider.name, "healthy": bool(healthy), "reason": reason})
        healthy_count = sum(bool(item["healthy"]) for item in states)
        status = HealthStatus.HEALTHY if healthy_count == len(states) else HealthStatus.DEGRADED if healthy_count else HealthStatus.UNAVAILABLE
        failed = [str(item["reason"]) for item in states if not item["healthy"]]
        return HealthCheckResult(
            "provider", "AI Provider", status,
            f"{healthy_count} of {len(states)} providers are available.",
            "; ".join(failed),
            (() if status is HealthStatus.HEALTHY else ("Check provider credentials, model configuration, and privacy settings.",)),
            {"providers": states},
        )
    return run


def voice_check(manager):
    def run():
        if manager is None:
            return HealthCheckResult("voice", "Voice", HealthStatus.UNAVAILABLE, "Voice Manager is not attached.", "The application runtime has not configured voice yet.", ("Start JARVIS normally and retry.",))
        health = manager.health()
        available = bool(health.get("available"))
        last_error = str(health.get("last_error") or "")
        status = HealthStatus.UNAVAILABLE if not available else HealthStatus.DEGRADED if last_error else HealthStatus.HEALTHY
        return HealthCheckResult(
            "voice", "Voice", status,
            "Voice worker is running." if available else "Voice worker is stopped.",
            last_error if last_error else "" if available else "The audio worker is closed or not alive.",
            (() if status is HealthStatus.HEALTHY else ("Restart JARVIS; verify microphone and audio dependencies.",)),
            health,
        )
    return run


def camera_check(vision_manager):
    def run():
        if vision_manager is None:
            return HealthCheckResult("camera", "Camera", HealthStatus.UNKNOWN, "Camera Manager is not attached.", "Camera is configured only after application startup.", ("Start JARVIS normally and retry.",))
        camera = vision_manager.camera
        state = camera.state.value
        error = camera.last_error or ""
        unavailable = state == "error"
        return HealthCheckResult(
            "camera", "Camera", HealthStatus.UNAVAILABLE if unavailable else HealthStatus.HEALTHY,
            f"Camera manager is {state}.",
            error,
            (() if not unavailable else ("Check camera privacy settings, connection, and configured index.",)),
            {"state": state, "active_consumers": sorted(camera.active_consumers()), "device_probe_performed": False},
        )
    return run


def plugin_check(manager):
    def run():
        if manager is None:
            return HealthCheckResult("plugins", "Plugins", HealthStatus.UNKNOWN, "Plugin Manager is not configured.")
        manager.discover()
        records = manager.list_plugins()
        unhealthy = [record for record in records if record.health.status.value not in {"healthy", "unknown"} or record.state.value in {"error", "incompatible"}]
        status = HealthStatus.DEGRADED if unhealthy else HealthStatus.HEALTHY
        return HealthCheckResult(
            "plugins", "Plugins", status,
            f"{len(records) - len(unhealthy)} of {len(records)} discovered plugins have no reported fault.",
            "; ".join(f"{record.manifest.plugin_id}: {record.last_error or record.health.message}" for record in unhealthy),
            (() if not unhealthy else ("Disable or inspect the named plugin; core JARVIS remains isolated.",)),
            {"plugins": [{"id": record.manifest.plugin_id, "state": record.state.value, "health": record.health.status.value} for record in records]},
        )
    return run


def database_check(path: str | Path):
    database = Path(path)

    def run():
        if not database.is_file():
            return HealthCheckResult("database", "Memory Database", HealthStatus.UNAVAILABLE, "Memory database does not exist.", "Durable memory has not been initialized or the file is missing.", ("Start a normal JARVIS session or restore a backup.",), {"file": database.name})
        try:
            uri = f"file:{database.resolve().as_posix()}?mode=ro"
            connection = sqlite3.connect(uri, uri=True, timeout=1.0)
            try:
                quick_check = str(connection.execute("PRAGMA quick_check").fetchone()[0])
                table_count = int(connection.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table'").fetchone()[0])
            finally:
                connection.close()
        except Exception as exc:
            return HealthCheckResult("database", "Memory Database", HealthStatus.UNAVAILABLE, "Memory database could not be read safely.", f"{type(exc).__name__} during read-only validation.", ("Restore the most recent verified backup; keep the current file for diagnosis.",), {"file": database.name})
        healthy = quick_check.lower() == "ok"
        return HealthCheckResult(
            "database", "Memory Database", HealthStatus.HEALTHY if healthy else HealthStatus.UNAVAILABLE,
            "Read-only integrity check passed." if healthy else "SQLite reported an integrity problem.",
            "" if healthy else quick_check[:200],
            (() if healthy else ("Restore a verified backup; do not overwrite the damaged file.",)),
            {"file": database.name, "tables": table_count, "quick_check": quick_check[:200]},
        )
    return run


def tool_check(registry, detector: RepeatedFailureDetector):
    def run():
        history = registry.history()
        if not history:
            return HealthCheckResult("tools", "Tools", HealthStatus.HEALTHY, "No tool failures are recorded yet.", evidence={"executions": 0, "success_rate": None})
        successful = sum(entry.status is ResultStatus.SUCCESS for entry in history)
        patterns = detector.analyze_tool_history(history)
        rate = successful / len(history)
        degraded = bool(patterns) or (len(history) >= 3 and rate < 0.8)
        return HealthCheckResult(
            "tools", "Tools", HealthStatus.DEGRADED if degraded else HealthStatus.HEALTHY,
            f"{successful} of {len(history)} recent tool executions succeeded ({rate:.0%}).",
            "; ".join(f"{item.subsystem}/{item.error_code} repeated {item.count} times" for item in patterns),
            (() if not degraded else ("Inspect the repeated tool/error pair and its verification evidence.",)),
            {"executions": len(history), "success_rate": round(rate, 4), "repeated_failures": [item.__dict__ for item in patterns]},
        )
    return run
