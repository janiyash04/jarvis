"""
Lets tool functions (assignments.py, google_services.py, actions.py) push
updates onto the dashboard UI without importing ui.py directly — keeps those
modules usable/testable on their own, and avoids import cycles.
"""

_ui = None


def set_ui(ui) -> None:
    global _ui
    _ui = ui


def push_assignments(text: str) -> None:
    if _ui is not None:
        _ui.set_assignments(text)


def push_panel(title: str, text: str) -> None:
    """Big full-screen text readout (calendar/Gmail results, and the
    fallback note when an opened app couldn't be embedded)."""
    if _ui is not None:
        _ui.set_panel(title, text)


def show_text_stage(title: str, tag: str, text: str) -> None:
    """Same big full-screen readout as push_panel, with an explicit tag
    (e.g. "LIVE FEED", "LIVE QUOTE") -- used by news.py/stocks.py."""
    if _ui is not None:
        _ui.set_info_stage(title, tag, text)


def push_news(items: list) -> None:
    """Fills the dashboard's WORLD // NEWS list with live headlines
    (2026-07-11 feeds fix). `items` is a list of {'title','meta'} dicts."""
    if _ui is not None and hasattr(_ui, "set_news"):
        _ui.set_news(items)


def push_chart(series: list, label: str = "", delta: str = "", up: bool = True) -> None:
    """Feeds the dashboard chart real numbers instead of demo data
    (2026-07-11 feeds fix)."""
    if _ui is not None and hasattr(_ui, "set_chart"):
        _ui.set_chart(series, label, delta, up)


def show_map(title: str, image_path: str) -> None:
    """Shows a real map image (see mapview.py) filling the dashboard."""
    if _ui is not None:
        _ui.set_map_stage(title, image_path)


def embed_app(app_name: str, pid: int) -> None:
    """Kicks off a best-effort attempt to reparent the just-launched app's
    own window into the dashboard as a live widget (see win32_embed.py)."""
    if _ui is not None:
        _ui.embed_app(app_name, pid)


def hide() -> None:
    """Hides the dashboard. If an app is currently embedded, its window is
    handed back (restored to a normal standalone window) first, so it
    doesn't just vanish along with the dashboard."""
    if _ui is not None:
        _ui.hide()


def show_dashboard() -> None:
    """Brings the dashboard to the front and keeps it there (cancels any
    pending sink-to-background timer)."""
    if _ui is not None:
        if hasattr(_ui, "show_dashboard_view"):
            _ui.show_dashboard_view()
        else:
            _ui.show()
        _ui.cancel_auto_hide()


def minimize_dashboard() -> None:
    """Minimizes the dashboard to the taskbar while Jarvis keeps running."""
    if _ui is not None and hasattr(_ui, "minimize_dashboard"):
        _ui.minimize_dashboard()
    elif _ui is not None:
        _ui.to_background()


def is_minimized() -> bool:
    """Expose dashboard state without coupling tools directly to ui.py."""
    return bool(_ui is not None and hasattr(_ui, "is_minimized") and _ui.is_minimized())


def is_available() -> bool:
    """Return whether a dashboard UI is attached for state verification."""
    return _ui is not None


def capture_ui_state() -> dict[str, object]:
    """Return the exact logical mode that a capture-safe token must preserve."""
    if _ui is None:
        return {"attached": False, "mode": "unavailable"}
    if hasattr(_ui, "capture_ui_state"):
        return {"attached": True, "mode": str(_ui.capture_ui_state())}
    return {
        "attached": True,
        "mode": "minimized" if is_minimized() else "full_dashboard",
    }


def exclude_for_capture() -> bool:
    """Exclude JARVIS before a screenshot without changing an existing minimum."""
    state = capture_ui_state()
    if not state["attached"] or state["mode"] in {"hidden", "minimized"}:
        return True
    if _ui is None:
        return True
    if hasattr(_ui, "exclude_for_capture"):
        return bool(_ui.exclude_for_capture())
    _ui.hide()
    return True


def restore_after_capture(state: dict[str, object]) -> None:
    """Restore the pre-capture mode; never promote a minimized dashboard."""
    if _ui is None or not state.get("attached"):
        return
    mode = str(state.get("mode", "hidden"))
    if mode in {"hidden", "minimized", "unavailable"}:
        return
    if hasattr(_ui, "restore_after_capture"):
        _ui.restore_after_capture(mode)
    else:
        _ui.show()


def dismiss_dashboard() -> None:
    """Gets Jarvis out of the way for real: minimizes the window and brings
    the taskbar back (2026-07-11 fix -- in kiosk fullscreen, merely sinking to
    the background still filled the screen). Falls back to the old wallpaper
    sink if minimize isn't available."""
    minimize_dashboard()


def pin_to_corner(corner: str = "bottom-right") -> None:
    """Shrinks Jarvis into a small always-on-top ring widget in a screen
    corner."""
    if _ui is not None:
        _ui.pin_to_corner(corner)


def unpin() -> None:
    """Restores the full-screen shell from pinned-corner mode."""
    if _ui is not None:
        _ui.unpin()


def enter_kiosk() -> None:
    """Kiosk fullscreen: hide the taskbar, force Jarvis edge-to-edge on top."""
    if _ui is not None and hasattr(_ui, "enter_kiosk"):
        _ui.enter_kiosk()


def exit_kiosk() -> None:
    """Leave kiosk mode: restore the Windows taskbar."""
    if _ui is not None and hasattr(_ui, "exit_kiosk"):
        _ui.exit_kiosk()


def open_widget(widget_type: str) -> None:
    """Opens a built-in floating widget by type name."""
    if _ui is not None and hasattr(_ui, "open_widget"):
        _ui.open_widget(widget_type)


def snap_widget(widget_type: str, corner: str) -> None:
    """Snaps a floating widget to a screen corner."""
    if _ui is not None and hasattr(_ui, "snap_widget"):
        _ui.snap_widget(widget_type, corner)


def resize_widget(widget_type: str, factor: float) -> None:
    """Grows/shrinks a floating widget by a factor."""
    if _ui is not None and hasattr(_ui, "resize_widget"):
        _ui.resize_widget(widget_type, factor)


def show_website(url: str, title: str = "") -> None:
    """Renders a website inside the dashboard as an iframe widget."""
    if _ui is not None and hasattr(_ui, "show_website"):
        _ui.show_website(url, title)


def get_website_state() -> dict[str, object]:
    """Return the last embedded navigation state for browser verification."""
    if _ui is None or not hasattr(_ui, "get_website_state"):
        return {"available": False, "url": "", "title": "", "status": "unavailable"}
    state = _ui.get_website_state()
    return {"available": True, **state}


def push_live_map(lat: float, lng: float, zoom: int = 13, markers: list = None, title: str = "") -> None:
    """Shows an interactive Leaflet map inside the dashboard (Block 10)."""
    if _ui is not None and hasattr(_ui, "set_live_map"):
        _ui.set_live_map(lat, lng, zoom, markers or [], title)


def open_camera() -> None:
    """Opens the live camera tile (Block 12)."""
    if _ui is not None and hasattr(_ui, "open_camera_widget"):
        _ui.open_camera_widget()


def close_camera() -> None:
    """Closes the live camera tile."""
    if _ui is not None and hasattr(_ui, "close_camera_widget"):
        _ui.close_camera_widget()


def push_camera_frame(data_url: str) -> None:
    """Pushes one webcam frame into the camera tile."""
    if _ui is not None and hasattr(_ui, "set_camera_frame"):
        _ui.set_camera_frame(data_url)


def push_click_target(x: int, y: int, w: int = 46, h: int = 46) -> None:
    """Flashes a highlight box where an automated click is about to land."""
    if _ui is not None and hasattr(_ui, "show_click_target"):
        _ui.show_click_target(x, y, w, h)


def close_widget(widget_type: str) -> None:
    """Closes one floating dashboard widget by type name."""
    if _ui is not None:
        _ui.close_widget(widget_type)


def close_all_widgets() -> None:
    """Closes every floating dashboard widget."""
    if _ui is not None:
        _ui.close_all_widgets()


def apply_ui_settings(settings=None) -> bool:
    """Apply persisted visual preferences when a dashboard is attached."""
    if _ui is None or not hasattr(_ui, "apply_ui_settings"):
        return False
    _ui.apply_ui_settings(settings)
    return True
