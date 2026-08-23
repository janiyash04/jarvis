"""Safe voice tools for inspecting and changing UI-only preferences."""

import json

import dashboard_bridge
from ui_system.runtime import get_ui_settings_store


_BOOLEAN_SETTINGS = {"reduced_motion"}
_FLOAT_SETTINGS = {"animation_intensity"}
_INTEGER_SETTINGS = {"orb_size"}
_STRING_SETTINGS = {"orb_corner", "dashboard_monitor", "widget_monitor", "theme"}
_ALL_SETTINGS = _BOOLEAN_SETTINGS | _FLOAT_SETTINGS | _INTEGER_SETTINGS | _STRING_SETTINGS


def coerce_ui_setting(setting: str, value: str) -> object:
    """Convert an external string without evaluating code or expressions."""
    key = setting.strip().lower().replace("-", "_").replace(" ", "_")
    raw = value.strip()
    if key not in _ALL_SETTINGS:
        raise KeyError(f"Unknown UI setting: {key}")
    if key in _BOOLEAN_SETTINGS:
        normalized = raw.lower()
        if normalized in {"true", "on", "yes", "enabled", "1"}:
            return True
        if normalized in {"false", "off", "no", "disabled", "0"}:
            return False
        raise ValueError(f"{key} expects on or off")
    if key in _FLOAT_SETTINGS:
        return float(raw)
    if key in _INTEGER_SETTINGS:
        return int(raw)
    return raw


def configure_ui_setting(setting: str, value: str) -> str:
    """Changes one JARVIS visual preference. Use for reduced motion,
    animation intensity, orb corner/size, monitor selection, or theme.

    Args:
        setting: Preference name: reduced_motion, animation_intensity,
            orb_corner, orb_size, dashboard_monitor, widget_monitor, or theme.
        value: New value expressed as text. Reduced motion accepts on/off;
            animation intensity is 0 through 1; orb size is 160 through 600.
    """
    key = setting.strip().lower().replace("-", "_").replace(" ", "_")
    try:
        parsed = coerce_ui_setting(key, value)
        updated = get_ui_settings_store().update(**{key: parsed})
    except (KeyError, TypeError, ValueError) as exc:
        return f"I couldn't change that UI preference: {exc}."
    dashboard_bridge.apply_ui_settings(updated)
    suffix = " It will use that display after the dashboard restarts." if key.endswith("monitor") else ""
    return f"Updated {key.replace('_', ' ')} to {parsed}.{suffix}"


def get_ui_settings() -> str:
    """Returns the current JARVIS visual and monitor preferences."""
    return json.dumps(get_ui_settings_store().load().as_dict(), sort_keys=True)
