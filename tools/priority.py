"""Structured adapters for the roadmap's priority legacy tools."""

from core.result import VerificationResult

from .models import PermissionLevel, ToolMetadata, VerificationStrategy
from .registry import ToolRegistry
from verification import VerificationKind, VerificationRequest
from verification.runtime import verification_engine


def _schema(**properties: str) -> dict[str, object]:
    return {
        "type": "object",
        "properties": {
            name: {"type": property_type}
            for name, property_type in properties.items()
        },
        "required": list(properties),
    }


def _output_schema() -> dict[str, object]:
    return {"type": "object", "required": ["status", "message", "verification"]}


def _legacy_open_application(app_name: str):
    """2026-10-11 (eval): this used to return actions.open_application's
    message STRING, dropping the window verification the desktop layer had
    already done -- every open was then judged "partial", the model retried,
    and four Notepads opened. Pass the structured result through instead."""
    from core import Result
    from desktop.runtime import get_desktop_manager

    result = get_desktop_manager().applications.open(app_name, timeout=8.0)
    if result.status.value != "failed":
        try:
            import dashboard_bridge

            dashboard_bridge.dismiss_dashboard()
        except Exception:
            pass
    return Result(
        status=result.status,
        message=result.message,
        data=dict(result.data),
        error_code=result.error_code,
        error_details=result.error_details,
        verification=result.verification,
    )


def _legacy_open_url(url: str):
    from browser import BrowserLocation
    from browser.runtime import get_browser_manager
    from core import Result

    result = get_browser_manager().navigate(url)
    if result.location is BrowserLocation.EXTERNAL and result.navigation_requested:
        import dashboard_bridge

        dashboard_bridge.dismiss_dashboard()
    return Result(
        status=result.status,
        message=result.message,
        data=result.as_dict(),
        error_code=result.error_code,
        verification=result.verification,
    )


def _legacy_show_dashboard() -> str:
    from actions import show_dashboard as implementation
    return implementation()


def _legacy_minimize_dashboard() -> str:
    from actions import dismiss_dashboard as implementation
    return implementation()


def _legacy_open_camera() -> str:
    from camera_feed import open_camera as implementation
    return implementation()


def _legacy_close_camera() -> str:
    from camera_feed import close_camera as implementation
    return implementation()


def _legacy_read_file(path: str) -> str:
    from actions import read_file as implementation
    return implementation(path)


def _legacy_write_file(path: str, content: str) -> str:
    from actions import _write_file_confirmed as implementation
    return implementation(path, content)


def _legacy_get_clipboard() -> str:
    from clipboard_tools import get_clipboard as implementation
    return implementation()


def _legacy_set_clipboard(text: str) -> str:
    from clipboard_tools import set_clipboard as implementation
    return implementation(text)


def _legacy_media_control(action: str) -> str:
    from actions import media_control as implementation
    return implementation(action)


def _legacy_get_datetime() -> str:
    from actions import get_datetime as implementation
    return implementation()


def _verify_dashboard_minimized(arguments: dict[str, object], raw: object) -> VerificationResult:
    import dashboard_bridge
    available = dashboard_bridge.is_available()
    observed = (
        "unavailable"
        if not available
        else "minimized" if dashboard_bridge.is_minimized() else "shown"
    )
    return verification_engine.verify(
        VerificationRequest(VerificationKind.DASHBOARD, "minimized", observed)
    )


def _verify_dashboard_shown(arguments: dict[str, object], raw: object) -> VerificationResult:
    import dashboard_bridge
    available = dashboard_bridge.is_available()
    observed = (
        "unavailable"
        if not available
        else "minimized" if dashboard_bridge.is_minimized() else "shown"
    )
    return verification_engine.verify(
        VerificationRequest(VerificationKind.DASHBOARD, "shown", observed)
    )


def _verify_camera_open(arguments: dict[str, object], raw: object) -> VerificationResult:
    from camera_feed import _feed
    verified = _feed.running
    return verification_engine.verify(
        VerificationRequest(VerificationKind.CAMERA, True, verified)
    )


def _verify_camera_closed(arguments: dict[str, object], raw: object) -> VerificationResult:
    from camera_feed import _feed
    verified = not _feed.running or _feed._stop.is_set()
    return verification_engine.verify(
        VerificationRequest(VerificationKind.CAMERA, True, verified)
    )


def _verify_file_write(arguments: dict[str, object], raw: object) -> VerificationResult:
    return verification_engine.verify(
        VerificationRequest(
            VerificationKind.FILE,
            str(arguments["content"]),
            context={"path": str(arguments["path"])},
        )
    )


def _verify_clipboard_write(arguments: dict[str, object], raw: object) -> VerificationResult:
    from clipboard_tools import get_clipboard
    actual = get_clipboard()
    return verification_engine.verify(
        VerificationRequest(
            VerificationKind.CLIPBOARD,
            str(arguments["text"]),
            actual,
        )
    )


def _register(
    registry: ToolRegistry,
    metadata: ToolMetadata,
    function,
    verifier=None,
) -> None:
    registry.register(metadata, function, verifier=verifier)


def build_priority_registry() -> ToolRegistry:
    from security.runtime import audit_log, permission_engine

    registry = ToolRegistry(
        permission_authorizer=permission_engine.authorize,
        audit_sink=audit_log.record_tool,
    )
    output = _output_schema()
    definitions = (
        (
            ToolMetadata(
                "app.open",
                "Open an application, file, or folder.",
                _schema(app_name="string"),
                output,
                timeout_seconds=10,
                verification_strategy=VerificationStrategy.PROCESS_STATE,
            ),
            _legacy_open_application,
            None,
        ),
        (
            ToolMetadata(
                "url.open",
                "Open a URL in the dashboard or browser.",
                _schema(url="string"),
                output,
                timeout_seconds=10,
                verification_strategy=VerificationStrategy.URL_STATE,
            ),
            _legacy_open_url,
            None,
        ),
        (
            ToolMetadata(
                "dashboard.show",
                "Show the dashboard explicitly.",
                _schema(),
                output,
                verification_strategy=VerificationStrategy.UI_STATE,
            ),
            _legacy_show_dashboard,
            _verify_dashboard_shown,
        ),
        (
            ToolMetadata(
                "dashboard.minimize",
                "Minimize the dashboard without stopping JARVIS.",
                _schema(),
                output,
                verification_strategy=VerificationStrategy.UI_STATE,
            ),
            _legacy_minimize_dashboard,
            _verify_dashboard_minimized,
        ),
        (
            ToolMetadata(
                "camera.open",
                "Start the on-demand camera feed.",
                _schema(),
                output,
                permission=PermissionLevel.SENSITIVE,
                verification_strategy=VerificationStrategy.CAMERA_STATE,
            ),
            _legacy_open_camera,
            _verify_camera_open,
        ),
        (
            ToolMetadata(
                "camera.close",
                "Stop the on-demand camera feed.",
                _schema(),
                output,
                permission=PermissionLevel.SENSITIVE,
                verification_strategy=VerificationStrategy.CAMERA_STATE,
            ),
            _legacy_close_camera,
            _verify_camera_closed,
        ),
        (
            ToolMetadata(
                "file.read",
                "Read a text file.",
                _schema(path="string"),
                output,
                permission=PermissionLevel.SENSITIVE,
            ),
            _legacy_read_file,
            None,
        ),
        (
            ToolMetadata(
                "file.write",
                "Write a text file after confirmation.",
                _schema(path="string", content="string"),
                output,
                permission=PermissionLevel.DESTRUCTIVE,
                destructive=True,
                requires_confirmation=True,
                verification_strategy=VerificationStrategy.FILE_READ_BACK,
            ),
            _legacy_write_file,
            _verify_file_write,
        ),
        (
            ToolMetadata(
                "clipboard.read",
                "Read clipboard text.",
                _schema(),
                output,
                permission=PermissionLevel.SENSITIVE,
            ),
            _legacy_get_clipboard,
            None,
        ),
        (
            ToolMetadata(
                "clipboard.write",
                "Write clipboard text.",
                _schema(text="string"),
                output,
                permission=PermissionLevel.SENSITIVE,
                verification_strategy=VerificationStrategy.CLIPBOARD_READ_BACK,
            ),
            _legacy_set_clipboard,
            _verify_clipboard_write,
        ),
        (
            ToolMetadata(
                "media.control",
                "Send a system media control key.",
                _schema(action="string"),
                output,
            ),
            _legacy_media_control,
            None,
        ),
        (
            ToolMetadata(
                "datetime.current",
                "Return the current local date and time.",
                _schema(),
                output,
                verification_strategy=VerificationStrategy.NOT_APPLICABLE,
            ),
            _legacy_get_datetime,
            None,
        ),
    )
    for metadata, function, verifier in definitions:
        _register(registry, metadata, function, verifier)
    return registry


priority_registry = build_priority_registry()


def open_application(app_name: str) -> dict[str, object]:
    """Open a specific application, file, or folder and return a structured result."""
    return priority_registry.execute("app.open", app_name=app_name).as_dict()


def open_url(url: str) -> dict[str, object]:
    """Open a specific URL and return requested and verification state."""
    return priority_registry.execute("url.open", url=url).as_dict()


def show_dashboard() -> dict[str, object]:
    """Explicitly restore the JARVIS dashboard."""
    return priority_registry.execute("dashboard.show").as_dict()


def dismiss_dashboard() -> dict[str, object]:
    """Minimize the dashboard while leaving JARVIS running."""
    return priority_registry.execute("dashboard.minimize").as_dict()


def open_camera() -> dict[str, object]:
    """Start the explicitly requested live camera feed."""
    return priority_registry.execute("camera.open").as_dict()


def close_camera() -> dict[str, object]:
    """Stop the live camera feed and release the device."""
    return priority_registry.execute("camera.close").as_dict()


def read_file(path: str) -> dict[str, object]:
    """Read text from a specific local file."""
    return priority_registry.execute("file.read", path=path).as_dict()


def write_file(path: str, content: str) -> dict[str, object]:
    """Confirm, write, and read back text in a specific local file."""
    import voice
    from security.runtime import confirmation_manager

    arguments = {"path": path, "content": content}
    token = None
    if voice.confirm(f"I want to write to the file at {path}."):
        token = confirmation_manager.issue(
            action="file.write",
            target=path,
            arguments=arguments,
        )
    return priority_registry.execute(
        "file.write",
        confirmation_token=token,
        **arguments,
    ).as_dict()


def get_clipboard() -> dict[str, object]:
    """Read the current Windows clipboard text."""
    return priority_registry.execute("clipboard.read").as_dict()


def set_clipboard(text: str) -> dict[str, object]:
    """Set and verify Windows clipboard text."""
    return priority_registry.execute("clipboard.write", text=text).as_dict()


def media_control(action: str) -> dict[str, object]:
    """Control playback, track selection, mute, or volume."""
    return priority_registry.execute("media.control", action=action).as_dict()


def get_datetime() -> dict[str, object]:
    """Return the current local date and time."""
    return priority_registry.execute("datetime.current").as_dict()
