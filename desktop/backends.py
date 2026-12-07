"""Lazy Windows production backends; importing this module changes no state."""

from __future__ import annotations

from pathlib import Path
import ctypes
import os
import subprocess
import webbrowser

from .models import ApplicationRecord, WindowInfo


class WindowsApplicationBackend:
    def launch(self, record: ApplicationRecord) -> int | None:
        command = record.launch_command
        if not command:
            raise FileNotFoundError(record.display_name)
        if record.metadata.get("path_target"):
            os.startfile(command[0])
            return None
        process = subprocess.Popen(list(command), shell=False)
        return int(process.pid)


class WindowsWindowBackend:
    def list_windows(self) -> list[WindowInfo]:
        if os.name != "nt":
            return []
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        active = int(user32.GetForegroundWindow())
        windows: list[WindowInfo] = []
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def visit(hwnd, _lparam):
            handle = int(hwnd)
            if not user32.IsWindowVisible(hwnd):
                return True
            length = int(user32.GetWindowTextLengthW(hwnd))
            if length <= 0:
                return True
            title_buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title_buffer, length + 1)
            title = title_buffer.value.strip()
            if not title:
                return True
            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return True
            width, height = int(rect.right - rect.left), int(rect.bottom - rect.top)
            if width <= 0 or height <= 0:
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            class_buffer = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, class_buffer, 256)
            windows.append(
                WindowInfo(
                    handle=handle,
                    process_id=int(pid.value),
                    title=title,
                    class_name=class_buffer.value,
                    bounds=(int(rect.left), int(rect.top), width, height),
                    visible=True,
                    minimized=bool(user32.IsIconic(hwnd)),
                    maximized=bool(user32.IsZoomed(hwnd)),
                    active=handle == active,
                )
            )
            return True

        user32.EnumWindows(callback_type(visit), 0)
        return windows

    def active_window(self) -> WindowInfo | None:
        if os.name != "nt":
            return None
        handle = int(ctypes.windll.user32.GetForegroundWindow())
        return next((window for window in self.list_windows() if window.handle == handle), None)

    def focus(self, handle: int) -> bool:
        if os.name != "nt" or handle <= 0:
            return False
        user32 = ctypes.windll.user32
        if not user32.IsWindow(handle):
            return False
        if user32.IsIconic(handle):
            user32.ShowWindow(handle, 9)  # SW_RESTORE
        else:
            user32.ShowWindow(handle, 5)  # SW_SHOW
        user32.BringWindowToTop(handle)
        user32.SetForegroundWindow(handle)
        if int(user32.GetForegroundWindow()) != handle:
            # 2026-10-30: Windows refuses SetForegroundWindow from a background
            # process (Jarvis runs hidden), so "open Chrome" found the window
            # but left it BEHIND -- "It's up" / "No it's not". A synthetic Alt
            # tap lifts the foreground lock; then retry once.
            user32.keybd_event(0x12, 0, 0, 0)
            user32.keybd_event(0x12, 0, 2, 0)
            user32.SetForegroundWindow(handle)
            user32.BringWindowToTop(handle)
        return int(user32.GetForegroundWindow()) == handle


class PyAutoGUIInputBackend:
    def __init__(self, gui_provider=None) -> None:
        self._gui_provider = gui_provider

    def _gui(self):
        if self._gui_provider is not None:
            gui = self._gui_provider()
        else:
            import pyautogui

            pyautogui.FAILSAFE = True
            pyautogui.PAUSE = 0.05
            gui = pyautogui
        if gui is None:
            raise RuntimeError("Desktop input control is unavailable")
        return gui

    def screen_size(self) -> tuple[int, int]:
        size = self._gui().size()
        return int(size[0]), int(size[1])

    def position(self) -> tuple[int, int]:
        point = self._gui().position()
        return int(point[0]), int(point[1])

    def move_to(self, x: int, y: int, duration: float = 0.0) -> None:
        self._gui().moveTo(x, y, duration=duration)

    def click(self, *, x=None, y=None, button="left", clicks=1) -> None:
        self._gui().click(x=x, y=y, button=button, clicks=clicks)

    def drag_to(self, x: int, y: int, duration: float, button: str) -> None:
        self._gui().dragTo(x, y, duration=duration, button=button)

    def scroll(self, amount: int) -> None:
        self._gui().scroll(amount)

    def write(self, text: str, interval: float = 0.0) -> None:
        self._gui().write(text, interval=interval)

    def press(self, key: str) -> None:
        self._gui().press(key)

    def hotkey(self, *keys: str) -> None:
        self._gui().hotkey(*keys)

    def release_buttons(self) -> None:
        gui = self._gui()
        for button in ("left", "middle", "right"):
            gui.mouseUp(button=button)


class WindowsClipboardBackend:
    def read_text(self) -> str | None:
        import win32clipboard as clipboard
        import win32con

        clipboard.OpenClipboard()
        try:
            if not clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                return None
            return clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
        finally:
            clipboard.CloseClipboard()

    def write_text(self, text: str) -> None:
        import win32clipboard as clipboard
        import win32con

        clipboard.OpenClipboard()
        try:
            clipboard.EmptyClipboard()
            clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
        finally:
            clipboard.CloseClipboard()

    def clear(self) -> None:
        import win32clipboard as clipboard

        clipboard.OpenClipboard()
        try:
            clipboard.EmptyClipboard()
        finally:
            clipboard.CloseClipboard()


class SystemBrowserBackend:
    def open(self, url: str) -> bool:
        return bool(webbrowser.open(url))


class WindowsMediaBackend:
    _KEYS = {
        "play_pause": 0xB3,
        "next": 0xB0,
        "previous": 0xB1,
        "stop": 0xB2,
        "volume_up": 0xAF,
        "volume_down": 0xAE,
        "mute": 0xAD,
    }

    def perform(self, action: str, *, amount: int = 1) -> None:
        key = self._KEYS[action]
        for _ in range(max(1, amount)):
            ctypes.windll.user32.keybd_event(key, 0, 0, 0)
            ctypes.windll.user32.keybd_event(key, 0, 2, 0)


class WindowsPowerBackend:
    def perform(self, action: str) -> bool:
        if action == "lock":
            return bool(ctypes.windll.user32.LockWorkStation())
        if action == "sleep":
            return bool(ctypes.windll.powrprof.SetSuspendState(0, 0, 0))
        commands = {
            "shutdown": ["shutdown", "/s", "/t", "8"],
            "restart": ["shutdown", "/r", "/t", "8"],
            "cancel": ["shutdown", "/a"],
        }
        # CREATE_NO_WINDOW: no console flash under pythonw (2026-07-15).
        result = subprocess.run(
            commands[action],
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return result.returncode == 0


class WindowsRecycleBackend:
    def recycle(self, path: Path) -> None:
        try:
            from send2trash import send2trash

            send2trash(str(path))
            return
        except ImportError:
            pass
        if os.name != "nt":
            raise RuntimeError("Recycle Bin support is unavailable")

        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [
                ("hwnd", ctypes.c_void_p),
                ("wFunc", ctypes.c_uint),
                ("pFrom", ctypes.c_wchar_p),
                ("pTo", ctypes.c_wchar_p),
                ("fFlags", ctypes.c_ushort),
                ("fAnyOperationsAborted", ctypes.c_bool),
                ("hNameMappings", ctypes.c_void_p),
                ("lpszProgressTitle", ctypes.c_wchar_p),
            ]

        operation = SHFILEOPSTRUCTW()
        operation.wFunc = 3  # FO_DELETE
        operation.pFrom = str(path) + "\0\0"
        operation.fFlags = 0x40 | 0x10 | 0x400  # ALLOWUNDO, NOCONFIRMATION, NOERRORUI
        result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
        if result != 0 or operation.fAnyOperationsAborted:
            raise OSError(result, "Windows could not move the target to the Recycle Bin")
