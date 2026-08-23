"""Monitor enumeration and deterministic disconnected-monitor fallback."""

from collections.abc import Callable
import ctypes
import ctypes.wintypes
import os

from .models import MonitorInfo


def enumerate_windows_monitors() -> tuple[MonitorInfo, ...]:
    if os.name != "nt":
        return (MonitorInfo("primary", (0, 0, 1920, 1080), (0, 0, 1920, 1040), True),)

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.wintypes.DWORD),
            ("rcMonitor", ctypes.wintypes.RECT),
            ("rcWork", ctypes.wintypes.RECT),
            ("dwFlags", ctypes.wintypes.DWORD),
            ("szDevice", ctypes.wintypes.WCHAR * 32),
        ]

    monitors: list[MonitorInfo] = []
    callback_type = ctypes.WINFUNCTYPE(
        ctypes.c_int,
        ctypes.wintypes.HMONITOR,
        ctypes.wintypes.HDC,
        ctypes.POINTER(ctypes.wintypes.RECT),
        ctypes.wintypes.LPARAM,
    )

    def callback(handle, _dc, _rect, _data):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(info)
        if ctypes.windll.user32.GetMonitorInfoW(handle, ctypes.byref(info)):
            monitor = info.rcMonitor
            work = info.rcWork
            monitors.append(MonitorInfo(
                info.szDevice or f"monitor-{len(monitors) + 1}",
                (monitor.left, monitor.top, monitor.right - monitor.left, monitor.bottom - monitor.top),
                (work.left, work.top, work.right - work.left, work.bottom - work.top),
                bool(info.dwFlags & 1),
            ))
        return 1

    ctypes.windll.user32.EnumDisplayMonitors(None, None, callback_type(callback), 0)
    return tuple(monitors) or (
        MonitorInfo("primary", (0, 0, 1920, 1080), (0, 0, 1920, 1040), True),
    )


class MonitorProvider:
    def __init__(self, enumerator: Callable[[], tuple[MonitorInfo, ...]] = enumerate_windows_monitors):
        self._enumerator = enumerator

    def list_monitors(self) -> tuple[MonitorInfo, ...]:
        return self._enumerator()

    def select(
        self,
        preference: str,
        *,
        active_monitor_id: str | None = None,
        last_monitor_id: str | None = None,
    ) -> MonitorInfo:
        monitors = self.list_monitors()
        by_id = {monitor.monitor_id: monitor for monitor in monitors}
        target = preference
        if preference == "active":
            target = active_monitor_id or "primary"
        elif preference == "last-used":
            target = last_monitor_id or "primary"
        if target in by_id:
            return by_id[target]
        return next((monitor for monitor in monitors if monitor.primary), monitors[0])
