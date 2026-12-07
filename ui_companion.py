"""Window geometry + Win32 helpers for the companion UI (2026-11-07).

Pure functions (geometry, fullscreen test) are unit-tested; the Win32 calls
are thin and best-effort -- any failure just leaves a plain rectangle window.
"""
from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path

LAYOUT_FILE = Path(__file__).with_name("jarvis_ui_layout.json")
ORB = 96
PILL = (440, 76)
PANEL_W = 420
PANEL_MAX_H = 680
MARGIN = 18


def load_prefs() -> dict:
    try:
        return json.loads(LAYOUT_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_prefs(prefs: dict) -> None:
    try:
        LAYOUT_FILE.write_text(json.dumps(prefs, indent=2), encoding="utf-8")
    except Exception:
        pass


def default_orb_xy(work: tuple[int, int, int, int], scale: float = 1.0) -> tuple[int, int]:
    wx, wy, ww, wh = work
    orb, margin = int(round(ORB * scale)), int(round(MARGIN * scale))
    return wx + ww - orb - margin, wy + wh - orb - margin


def clamp_orb(xy, work, orb: int = ORB) -> tuple[int, int]:
    wx, wy, ww, wh = work
    x, y = xy
    return (min(max(int(x), wx), wx + ww - orb), min(max(int(y), wy), wy + wh - orb))


def dpi_scale(hwnd: int) -> float:
    """Windows display scaling for the window (1.0 = 100 %, 1.5 = 150 %).
    WebView2 makes the process DPI-aware, so window sizes are physical
    pixels: a 96 px orb at 150 % looked like a 64 px one."""
    u = _user32()
    if not u or not hwnd:
        return 1.0
    try:
        with _dpi_aware():
            dpi = u.GetDpiForWindow(hwnd)
        return max(1.0, dpi / 96.0) if dpi else 1.0
    except Exception:
        return 1.0


def geometry(layout: str, orb_xy, work, scale: float = 1.0) -> tuple[int, int, int, int]:
    """(x, y, w, h) for a layout. The pill and panel grow out of the orb's
    corner: right-aligned when the orb is on the right half, left otherwise;
    upward when it's in the lower half, downward otherwise."""
    wx, wy, ww, wh = work
    orb = int(round(ORB * scale))
    margin = int(round(MARGIN * scale))
    ox, oy = clamp_orb(orb_xy, work, orb)
    if layout == "orb":
        return ox, oy, orb, orb
    if layout == "full":
        return wx, wy, ww, wh
    if layout == "pill":
        w, h = int(PILL[0] * scale), int(PILL[1] * scale)
    else:
        w, h = int(PANEL_W * scale), int(min(PANEL_MAX_H * scale, wh - 2 * margin))
    right_side = ox + orb / 2 > wx + ww / 2
    lower_half = oy + orb / 2 > wy + wh / 2
    x = ox + orb - w if right_side else ox
    y = oy + orb - h if lower_half else oy
    x = min(max(x, wx + margin // 2), wx + ww - w - margin // 2)
    y = min(max(y, wy + margin // 2), wy + wh - h - margin // 2)
    return int(x), int(y), int(w), int(h)


def corner_radius(layout: str, w: int, h: int) -> int:
    return {"orb": w, "pill": h, "panel": 44}.get(layout, 0)


def is_fullscreen(fg_rect, monitor_rect, fg_class: str = "") -> bool:
    """True when the foreground window covers its whole monitor (a game,
    a full-screen video, a presentation) -- the desktop itself excluded."""
    if not fg_rect or not monitor_rect or fg_class in ("Progman", "WorkerW", "Shell_TrayWnd"):
        return False
    l, t, r, b = fg_rect
    ml, mt, mr, mb = monitor_rect
    return l <= ml and t <= mt and r >= mr and b >= mb


# ----------------------------------------------------------------- Win32

def _user32():
    return ctypes.windll.user32 if os.name == "nt" else None


class _dpi_aware:
    """Run Win32 calls as a per-monitor-DPI-aware thread. WebView2 makes the
    WINDOW DPI-aware but Python's threads are not, so without this Windows
    rescales every coordinate we pass (asked 144x144 at 1563,875 -> got a
    176x88 window at 2416,1384)."""

    def __enter__(self):
        self._old = None
        u = _user32()
        if u is not None:
            try:
                u.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
                self._old = u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
            except Exception:
                self._old = None
        return self

    def __exit__(self, *exc):
        u = _user32()
        if u is not None and self._old:
            try:
                u.SetThreadDpiAwarenessContext(ctypes.c_void_p(self._old))
            except Exception:
                pass
        return False


def work_area_for(hwnd: int, fallback):
    """Physical-pixel work area (screen minus taskbar) of the window's monitor."""
    u = _user32()
    if not u:
        return fallback
    try:
        import ctypes.wintypes as wt

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]
        with _dpi_aware():
            mon = u.MonitorFromWindow(hwnd, 2) if hwnd else u.MonitorFromPoint(wt.POINT(0, 0), 1)
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(MONITORINFO)
            if not u.GetMonitorInfoW(mon, ctypes.byref(info)):
                return fallback
        r = info.rcWork
        return (r.left, r.top, r.right - r.left, r.bottom - r.top)
    except Exception:
        return fallback


def _dwm_style(hwnd: int, layout: str) -> None:
    """Windows 11: rounded corners and no grey 1-px border on the companion
    window (the region clip isn't honoured for WebView2 windows)."""
    try:
        dwm = ctypes.windll.dwmapi
        corner = ctypes.c_int(2 if layout in ("orb", "pill", "panel") else 0)  # ROUND / DEFAULT
        dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner), 4)
        border = ctypes.c_uint(0xFFFFFFFE if layout in ("orb", "pill", "panel") else 0xFFFFFFFF)  # NONE / DEFAULT
        dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border), 4)
    except Exception:
        pass


def shape(hwnd: int, layout: str, w: int, h: int) -> None:
    """Round the window: a circle for the orb, a capsule for the pill,
    rounded corners for the panel, a plain rectangle for the dashboard."""
    u = _user32()
    if not u or not hwnd:
        return
    _dwm_style(hwnd, layout)
    try:
        radius = corner_radius(layout, w, h)
        if layout == "panel":
            radius = int(radius * dpi_scale(hwnd))
        if radius <= 0:
            u.SetWindowRgn(hwnd, None, True)
            return
        gdi = ctypes.windll.gdi32
        region = gdi.CreateRoundRectRgn(0, 0, w + 1, h + 1, radius, radius)
        with _dpi_aware():
            ok = u.SetWindowRgn(hwnd, region, True)  # the system owns the region now
        if not ok and not getattr(shape, "_warned", False):
            shape._warned = True
            print(f"[ui] SetWindowRgn failed ({ctypes.GetLastError()})")
    except Exception:
        pass


def make_tiny_capable(hwnd: int) -> None:
    """Windows won't size a window with a resizable frame below its minimum
    track size (asked 144x144, got 176x88 at 150 %). The companion window
    doesn't need a sizing frame or caption, so drop those styles."""
    u = _user32()
    if not u or not hwnd:
        return
    GWL_STYLE = -16
    WS_THICKFRAME, WS_CAPTION, WS_MAXIMIZEBOX, WS_MINIMIZEBOX = 0x00040000, 0x00C00000, 0x00010000, 0x00020000
    SWP = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020  # NOSIZE|NOMOVE|NOZORDER|NOACTIVATE|FRAMECHANGED
    try:
        get = getattr(u, "GetWindowLongPtrW", u.GetWindowLongW)
        set_ = getattr(u, "SetWindowLongPtrW", u.SetWindowLongW)
        get.restype = ctypes.c_ssize_t
        set_.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        with _dpi_aware():
            style = get(hwnd, GWL_STYLE)
            new = style & ~(WS_THICKFRAME | WS_CAPTION | WS_MAXIMIZEBOX | WS_MINIMIZEBOX)
            if new != style:
                set_(hwnd, GWL_STYLE, new)
                u.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP)
            if not getattr(make_tiny_capable, "_logged", False):
                make_tiny_capable._logged = True
                print(f"[ui] window style {style:#x} -> {get(hwnd, GWL_STYLE):#x}; min track "
                      f"{u.GetSystemMetrics(34)}x{u.GetSystemMetrics(35)}")
    except Exception as exc:
        print(f"[ui] style change failed: {exc}")


def place(hwnd: int, x: int, y: int, w: int, h: int, *, topmost: bool, activate: bool) -> None:
    """Move/size/show WITHOUT stealing focus unless activate=True."""
    u = _user32()
    if not u or not hwnd:
        return
    HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
    SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x0010, 0x0040
    flags = SWP_SHOWWINDOW | (0 if activate else SWP_NOACTIVATE)
    try:
        with _dpi_aware():
            u.ShowWindow(hwnd, 9 if activate else 4)  # SW_RESTORE / SW_SHOWNOACTIVATE
            u.SetWindowPos(hwnd, HWND_TOPMOST if topmost else HWND_NOTOPMOST, x, y, w, h, flags)
            if activate:
                u.SetForegroundWindow(hwnd)
    except Exception:
        pass


def hide(hwnd: int) -> None:
    u = _user32()
    if u and hwnd:
        try:
            u.ShowWindow(hwnd, 0)
        except Exception:
            pass


def window_rect(hwnd: int):
    u = _user32()
    if not u or not hwnd:
        return None
    import ctypes.wintypes as wt
    r = wt.RECT()
    with _dpi_aware():
        ok = u.GetWindowRect(hwnd, ctypes.byref(r))
    return (r.left, r.top, r.right, r.bottom) if ok else None


def foreground_is_fullscreen(own_hwnd: int) -> bool:
    u = _user32()
    if not u:
        return False
    try:
        import ctypes.wintypes as wt
        fg = u.GetForegroundWindow()
        if not fg or fg == own_hwnd:
            return False
        buf = ctypes.create_unicode_buffer(64)
        u.GetClassNameW(fg, buf, 64)
        # Click-through overlays (screen recorders, the "Claude is using your
        # computer" frame) cover the screen too -- they aren't a game/video.
        ex = u.GetWindowLongW(fg, -20)  # GWL_EXSTYLE
        if ex & 0x20 or ex & 0x08000000:  # WS_EX_TRANSPARENT / WS_EX_NOACTIVATE
            return False
        rect = window_rect(fg)

        class MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]
        with _dpi_aware():
            mon = u.MonitorFromWindow(fg, 2)
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(MONITORINFO)
            if not u.GetMonitorInfoW(mon, ctypes.byref(info)):
                return False
        m = info.rcMonitor
        full = is_fullscreen(rect, (m.left, m.top, m.right, m.bottom), buf.value)
        foreground_is_fullscreen.last = (buf.value, rect)
        return full
    except Exception:
        return False
