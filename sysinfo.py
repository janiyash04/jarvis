"""
Real-time system diagnostics -- 2026-07-10 "combined Jarvis" pass
(maninalabs capability #9: "Live system status, performance, and health at
a glance").

Two consumers:
- get_system_diagnostics(): an AI-callable tool ("run a diagnostic",
  "how's my system doing") that also pushes a widget onto the dashboard.
- start_ticker(ui): a background thread that replaces the dashboard's
  static demo market ticker with LIVE system stats every few seconds.

No new dependencies: RAM/battery/uptime via ctypes (Win32), disk via
shutil, CPU via the stdlib-launched `typeperf` counter (with graceful
degradation if the counter name is localized on non-English Windows).
"""

import ctypes
import shutil
import subprocess
import threading
import time

import dashboard_bridge


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte), ("SystemStatusFlag", ctypes.c_byte),
        ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


def _ram():
    st = _MEMORYSTATUSEX()
    st.dwLength = ctypes.sizeof(st)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
    used_gb = (st.ullTotalPhys - st.ullAvailPhys) / (1024 ** 3)
    total_gb = st.ullTotalPhys / (1024 ** 3)
    return st.dwMemoryLoad, used_gb, total_gb


def _battery():
    st = _SYSTEM_POWER_STATUS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st)):
        return None, None
    pct = st.BatteryLifePercent
    return (None if pct in (255, -1) else pct), (st.ACLineStatus == 1)


def _uptime_hours():
    return ctypes.windll.kernel32.GetTickCount64() / 3_600_000


def _cpu_percent(timeout: float = 6.0):
    """One-shot CPU load via typeperf. Returns None quietly on any failure
    (non-English counter names, restricted environments)."""
    try:
        # 2026-07-15 bug fix (live-reported): under pythonw (start_jarvis.vbs)
        # every subprocess without CREATE_NO_WINDOW flashes a console window.
        # This runs on the ticker loop, so the user saw a console "blinking"
        # open and closed every few seconds.
        out = subprocess.run(
            ["typeperf", r"\Processor(_Total)\% Processor Time", "-sc", "1"],
            capture_output=True, text=True, timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
        for line in reversed(out.strip().splitlines()):
            parts = [p.strip().strip('"') for p in line.split(",")]
            if len(parts) >= 2:
                try:
                    return round(float(parts[1]))
                except ValueError:
                    continue
    except Exception:
        pass
    return None


def get_system_diagnostics() -> str:
    """Runs a live system diagnostic: CPU load, memory (RAM) usage, disk
    space, battery level, and how long the PC has been on. Call when the
    user asks how the system/PC is doing, to run a diagnostic, whether
    something is slow, or about memory/disk/battery/CPU.
    """
    lines = []
    cpu = _cpu_percent()
    if cpu is not None:
        lines.append(f"CPU load: {cpu}%")
    load, used_gb, total_gb = _ram()
    lines.append(f"Memory: {load}% used ({used_gb:.1f} of {total_gb:.0f} GB)")
    du = shutil.disk_usage("C:\\")
    lines.append(f"Disk C: {du.used / du.total * 100:.0f}% full ({du.free / (1024**3):.0f} GB free)")
    pct, plugged = _battery()
    if pct is not None:
        lines.append(f"Battery: {pct}%{' (plugged in)' if plugged else ' (on battery)'}")
    lines.append(f"Uptime: {_uptime_hours():.1f} hours")

    report = "\n".join(lines)
    dashboard_bridge.show_text_stage("System Diagnostics", "LIVE", report)
    return report


# ── live dashboard ticker ────────────────────────────────────────────────

_ticker_started = False


def start_ticker(ui, interval: float = 8.0) -> None:
    """Replaces the dashboard's static demo market ticker with live system
    stats, refreshed every `interval` seconds on a daemon thread. Failures
    are swallowed -- a broken ticker should never take anything else down."""
    global _ticker_started
    if _ticker_started:
        return
    _ticker_started = True

    def _loop():
        while True:
            try:
                # 2026-11-07: only poll when the dashboard is on screen and no game is running
                try:
                    import game_mode
                    if game_mode.active() or getattr(ui, 'layout', 'full') != 'full':
                        time.sleep(interval)
                        continue
                except Exception:
                    pass
                items = []
                cpu = _cpu_percent(timeout=4)
                if cpu is not None:
                    items.append({"label": "CPU", "value": f"{cpu}%", "delta": "", "up": cpu < 80})
                load, used_gb, total_gb = _ram()
                items.append({"label": "RAM", "value": f"{load}%", "delta": f"{used_gb:.1f}/{total_gb:.0f}GB", "up": load < 85})
                du = shutil.disk_usage("C:\\")
                items.append({"label": "DISK C:", "value": f"{du.free / (1024**3):.0f}GB FREE", "delta": "", "up": du.free / du.total > 0.1})
                pct, plugged = _battery()
                if pct is not None:
                    items.append({"label": "BATTERY", "value": f"{pct}%", "delta": "AC" if plugged else "DC", "up": plugged or pct > 25})
                items.append({"label": "UPTIME", "value": f"{_uptime_hours():.1f}H", "delta": "", "up": True})
                ui._call_js("jarvis.setTicker", items)
            except Exception:
                pass
            time.sleep(interval)

    threading.Thread(target=_loop, daemon=True).start()
