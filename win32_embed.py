"""
Best-effort embedding of a real Windows application's window into a frame
inside the Jarvis dashboard, using pywin32 to reparent the app's own window
handle — so "open notepad" (etc.) shows its actual live window as a widget
on Jarvis's screen, instead of a separate floating window elsewhere.

HONESTY NOTE: this is a genuine hack (SetParent + stripping the window's
own title bar/border style), not an officially supported operation, and it
is not this codebase's own window to control -- it's someone else's. It
tends to work for classic win32 apps (Notepad, mspaint, most desktop
utilities) and many Electron apps (VS Code, Slack desktop), but can fail,
render incorrectly, or refuse outright for modern packaged/UWP apps (the
newer Calculator/Settings, which run inside an ApplicationFrameHost
container), elevated (admin) processes (Windows blocks cross-privilege
window reparenting), or apps with unusual window hierarchies. Every
function here returns a plain falsy value on failure rather than raising --
callers should treat that as "let it open in its own normal window instead",
which is the expected, non-buggy outcome for an app that won't embed.
"""

import time

try:
    import win32gui
    import win32con
    import win32process
    import win32api
    _AVAILABLE = True
except ImportError:
    _AVAILABLE = False

_CONTAINER_CLASS_NAME = "JarvisEmbedContainer"
_container_class_registered = False


def is_available() -> bool:
    return _AVAILABLE


def find_window_by_title(title: str, timeout: float = 6.0):
    """Polls for a top-level window with an exact title match -- used to find
    Jarvis's own pywebview window handle (2026-07-11: the webview rewrite has
    no direct Tkinter-style winfo_id(), so this is how the UI locates its own
    HWND to toggle topmost / use as the parent for the embed container)."""
    if not _AVAILABLE:
        return None
    deadline = time.time() + timeout
    while time.time() < deadline:
        hwnd = win32gui.FindWindow(None, title)
        if hwnd:
            return hwnd
        time.sleep(0.1)
    return None


def set_topmost(hwnd, on: bool) -> None:
    """Toggles a window's always-on-top state directly via WinAPI. Used to
    drop Jarvis's own topmost flag the moment it launches an app that might
    not end up embeddable -- otherwise that app's real, separate window
    would be invisible underneath Jarvis's fullscreen, always-on-top,
    opaque-glass dashboard the whole time (see the 2026-07-11 fix notes in
    ui.py) -- and to restore it afterward."""
    if not _AVAILABLE or not hwnd:
        return
    try:
        insert_after = win32con.HWND_TOPMOST if on else win32con.HWND_NOTOPMOST
        win32gui.SetWindowPos(hwnd, insert_after, 0, 0, 0, 0, win32con.SWP_NOMOVE | win32con.SWP_NOSIZE)
    except Exception as e:
        print(f"[win32_embed] Couldn't change topmost state: {e}")


def _ensure_container_class() -> None:
    global _container_class_registered
    if _container_class_registered or not _AVAILABLE:
        return
    try:
        wc = win32gui.WNDCLASS()
        wc.lpszClassName = _CONTAINER_CLASS_NAME
        wc.lpfnWndProc = win32gui.DefWindowProc
        wc.hInstance = win32api.GetModuleHandle(None)
        win32gui.RegisterClass(wc)
        _container_class_registered = True
    except Exception as e:
        # already registered from a previous run in the same process, or a
        # genuine failure -- either way, CreateWindowEx below will surface
        # any real problem
        print(f"[win32_embed] Container class registration note: {e}")
        _container_class_registered = True


def create_container(parent_hwnd: int, x: int, y: int, w: int, h: int):
    """Creates a plain, invisible-content child window at an exact pixel
    rectangle within Jarvis's own webview window -- this is the "frame" a
    launched app's window gets reparented into (see embed_pid_into), taking
    the place of the Tkinter Frame the old version used. Returns the new
    window's handle, or None on failure."""
    if not _AVAILABLE:
        return None
    _ensure_container_class()
    try:
        return win32gui.CreateWindowEx(
            0, _CONTAINER_CLASS_NAME, "", win32con.WS_CHILD | win32con.WS_VISIBLE,
            x, y, w, h, parent_hwnd, 0, win32api.GetModuleHandle(None), None,
        )
    except Exception as e:
        print(f"[win32_embed] Couldn't create the embed container window: {e}")
        return None


def destroy_container(hwnd) -> None:
    if not _AVAILABLE or not hwnd:
        return
    try:
        win32gui.DestroyWindow(hwnd)
    except Exception:
        pass


def _find_window_for_pid(pid: int, timeout: float):
    """Polls for the first visible, titled top-level window belonging to
    `pid` (or one of its child processes isn't checked -- just the exact
    pid handed to us, which is the direct child process we just launched)."""
    deadline = time.time() + timeout
    found = []

    def _enum(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        if not win32gui.GetWindowText(hwnd):
            return
        try:
            _, win_pid = win32process.GetWindowThreadProcessId(hwnd)
        except Exception:
            return
        if win_pid == pid:
            found.append(hwnd)

    while time.time() < deadline:
        found.clear()
        try:
            win32gui.EnumWindows(_enum, None)
        except Exception:
            return None
        if found:
            return found[0]
        time.sleep(0.3)
    return None


def embed_pid_into(pid: int, container_hwnd: int, timeout: float = 6.0):
    """Finds the launched process's main window and reparents it into
    container_hwnd, sized to fill it. Returns the window handle (hwnd) on
    apparent success, or None if no window was found or reparenting failed
    -- callers should treat None as "let it open normally instead"."""
    if not _AVAILABLE:
        return None
    hwnd = _find_window_for_pid(pid, timeout)
    if not hwnd:
        return None
    try:
        # strip the title bar/border -- the Jarvis frame provides the
        # framing now, and a nested title bar would look wrong/be unusable
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
        style &= ~(win32con.WS_CAPTION | win32con.WS_THICKFRAME | win32con.WS_BORDER | win32con.WS_DLGFRAME)
        style |= win32con.WS_CHILD
        win32gui.SetWindowLong(hwnd, win32con.GWL_STYLE, style)
        win32gui.SetParent(hwnd, container_hwnd)
        _resize(hwnd, container_hwnd)
        return hwnd
    except Exception as e:
        print(f"[win32_embed] Couldn't embed window for pid {pid}: {e}")
        return None


def _resize(hwnd, container_hwnd):
    try:
        left, top, right, bottom = win32gui.GetClientRect(container_hwnd)
        win32gui.MoveWindow(hwnd, 0, 0, right - left, bottom - top, True)
    except Exception:
        pass


def resize_embedded(hwnd, container_hwnd) -> None:
    """Call again if the container's size ever changes, to keep the
    embedded app filling the frame."""
    if not _AVAILABLE or not hwnd:
        return
    _resize(hwnd, container_hwnd)


def move_container(container_hwnd, x: int, y: int, w: int, h: int) -> None:
    """Repositions/resizes an embed container within Jarvis's window -- used
    by the multi-window embed manager (2026-07-11 part 2) to keep each
    embedded app's Win32 container glued to its movable HTML widget as the
    user drags/resizes it. No-ops safely on a dead/missing handle."""
    if not _AVAILABLE or not container_hwnd:
        return
    try:
        win32gui.MoveWindow(container_hwnd, int(x), int(y), int(w), int(h), True)
    except Exception:
        pass  # container or its child may have been destroyed -- harmless


def raise_container(container_hwnd) -> None:
    """Brings one embed container above its sibling containers (so the app
    widget the user just clicked comes to the front among overlapping
    embedded windows). SWP_NOACTIVATE keeps focus/typing behaviour sane."""
    if not _AVAILABLE or not container_hwnd:
        return
    try:
        win32gui.SetWindowPos(
            container_hwnd, win32con.HWND_TOP, 0, 0, 0, 0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
        )
    except Exception:
        pass


def _set_taskbar_visible(visible: bool) -> None:
    """Shows or hides the Windows taskbar(s) system-wide -- the primary
    Shell_TrayWnd plus any Shell_SecondaryTrayWnd on other monitors. Used for
    the true-kiosk fullscreen mode (2026-07-11). Hiding the taskbar is a
    system-wide change, so callers MUST guarantee it gets restored (ui.py
    registers atexit + restores on quit) so a crash can't leave the user
    without a taskbar past the next process exit."""
    if not _AVAILABLE:
        return
    show = win32con.SW_SHOW if visible else win32con.SW_HIDE
    try:
        for cls in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            hwnd = win32gui.FindWindow(cls, None)
            while hwnd:
                try:
                    win32gui.ShowWindow(hwnd, show)
                except Exception:
                    pass
                hwnd = win32gui.FindWindowEx(0, hwnd, cls, None)
    except Exception as e:
        print(f"[win32_embed] Couldn't {'show' if visible else 'hide'} the taskbar: {e}")


def hide_taskbar() -> None:
    """Hides the Windows taskbar for kiosk fullscreen."""
    _set_taskbar_visible(False)


def show_taskbar() -> None:
    """Restores the Windows taskbar. Safe to call even if it was never
    hidden (ShowWindow(SW_SHOW) on an already-visible window is a no-op)."""
    _set_taskbar_visible(True)


def release(hwnd) -> None:
    """Hands an embedded window back: restores its normal title bar/border,
    unparents it back to the desktop, and repositions it somewhere sane and
    visible. Called before the dashboard hides/sleeps, so the app the user
    opened keeps existing as a normal window instead of getting hidden or
    orphaned inside Jarvis's (about-to-vanish) window."""
    if not _AVAILABLE or not hwnd:
        return
    try:
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
        style &= ~win32con.WS_CHILD
        style |= win32con.WS_CAPTION | win32con.WS_THICKFRAME | win32con.WS_BORDER | win32con.WS_DLGFRAME
        win32gui.SetWindowLong(hwnd, win32con.GWL_STYLE, style)
        win32gui.SetParent(hwnd, None)
        win32gui.MoveWindow(hwnd, 120, 90, 1000, 720, True)
        win32gui.SetForegroundWindow(hwnd)
    except Exception as e:
        print(f"[win32_embed] Couldn't release embedded window cleanly: {e}")
