"""Screen-off and sleep timeouts via powercfg, with read-back (2026-10-25).

Why: "keep the screen on for 30 minutes" used to go through run_command or a
non-existent ms-settings page, fail, and then the model claimed it worked.
This does it deterministically and reports what Windows actually has set.
"""
from __future__ import annotations

import re
import subprocess

# (powercfg /change name prefix, subgroup alias, setting alias)
_KINDS = {
    "screen": ("monitor-timeout", "SUB_VIDEO", "VIDEOIDLE"),
    "sleep": ("standby-timeout", "SUB_SLEEP", "STANDBYIDLE"),
}
_ALIASES = {"display": "screen", "monitor": "screen", "screen": "screen",
            "sleep": "sleep", "standby": "sleep", "pc": "sleep", "computer": "sleep"}


def _run(args: list[str]) -> str:
    r = subprocess.run(["powercfg", *args], capture_output=True, text=True, timeout=15,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "powercfg failed").strip()[:160])
    return r.stdout


def _kind(name: str) -> str:
    key = _ALIASES.get((name or "screen").strip().lower())
    if key is None:
        raise ValueError("timeout must be 'screen' or 'sleep'")
    return key


def _read_minutes(kind: str) -> dict[str, int]:
    _, sub, setting = _KINDS[kind]
    out = _run(["/query", "SCHEME_CURRENT", sub, setting])
    found = {}
    for label, key in (("AC", "plugged_in"), ("DC", "on_battery")):
        m = re.search(rf"Current {label} Power Setting Index:\s*0x([0-9a-fA-F]+)", out)
        if m:
            found[key] = int(m.group(1), 16) // 60
    return found


def _fmt(minutes: int) -> str:
    return "never" if minutes == 0 else f"{minutes} minute{'s' if minutes != 1 else ''}"


def get_power_timeouts() -> dict:
    """Current screen-off and sleep timeouts (minutes; 0 = never)."""
    result = {}
    for kind in _KINDS:
        try:
            result[kind] = _read_minutes(kind)
        except Exception as e:
            result[kind] = {"error": str(e)}
    parts = []
    for kind, label in (("screen", "Screen turns off"), ("sleep", "PC sleeps")):
        v = result.get(kind, {})
        if "plugged_in" in v:
            text = f"{label} after {_fmt(v['plugged_in'])} plugged in"
            if "on_battery" in v and v["on_battery"] != v["plugged_in"]:
                text += f", {_fmt(v['on_battery'])} on battery"
            parts.append(text)
    result["summary"] = "; ".join(parts) + "." if parts else "Couldn't read the power settings."
    return result


def set_power_timeout(timeout: str = "screen", minutes: int = 30, when: str = "both") -> dict:
    """Set the screen-off or sleep timeout. minutes=0 means never.
    when: 'plugged_in', 'on_battery' or 'both'."""
    kind = _kind(timeout)
    try:
        minutes = int(minutes)
    except (TypeError, ValueError):
        return {"ok": False, "verified": False, "message": f"'{minutes}' isn't a number of minutes."}
    if not 0 <= minutes <= 1440:
        return {"ok": False, "verified": False, "message": "Minutes must be between 0 and 1440."}
    prefix = _KINDS[kind][0]
    targets = {"plugged_in": ["ac"], "on_battery": ["dc"]}.get(when, ["ac", "dc"])
    try:
        for suffix in targets:
            _run(["/change", f"{prefix}-{suffix}", str(minutes)])
        now = _read_minutes(kind)
    except Exception as e:
        return {"ok": False, "verified": False, "message": f"powercfg failed: {e}"}
    wanted = {"ac": "plugged_in", "dc": "on_battery"}
    ok = all(now.get(wanted[s]) == minutes for s in targets if wanted[s] in now) and bool(now)
    label = "Screen turns off" if kind == "screen" else "PC sleeps"
    msg = (f"{label} after {_fmt(minutes)} now (checked in Windows)." if ok
           else f"Windows still reports {now} after trying to set {minutes} minutes.")
    return {"ok": ok, "verified": ok, "message": msg, "current_minutes": now}
