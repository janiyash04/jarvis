"""Typing must land in the intended window, never the console JARVIS runs in.

Established by a standalone diagnostic on 2026-09-08: pyautogui.write,
pyautogui.press, pynput and clipboard-paste ALL delivered characters
perfectly -- straight into cmd.exe, because the terminal JARVIS was launched
from had focus the whole time. The executor resolved "the active window",
got the console, passed the "verified handle" check, and typed the answer
onto the command prompt. Every method worked; the target was wrong.

These tests use a fake desktop manager so no real window is touched.
"""

import sys
import types
import unittest
from dataclasses import dataclass


@dataclass
class FakeWindow:
    handle: int
    title: str
    class_name: str = "Chrome_WidgetWin_1"
    process_id: int = 4242
    minimized: bool = False
    active: bool = False
    visible: bool = True


class FakeWindows:
    def __init__(self, windows, active_handle):
        self._windows = windows
        self.active_handle = active_handle
        self.focused = []

    def list_windows(self):
        return tuple(self._windows)

    def get_active_window(self):
        return next((w for w in self._windows if w.handle == self.active_handle), None)

    def focus_and_verify(self, handle, *, timeout=1.0):
        from core.result import VerificationResult, VerificationStatus
        self.focused.append(handle)
        self.active_handle = handle
        return VerificationResult(VerificationStatus.VERIFIED, True, "focused")


class FakeInput:
    def __init__(self):
        self.typed = []

    def safe_type(self, text, *, target_window, interval=0.02):
        from core.result import Result
        self.typed.append((text, target_window))
        return Result.success(f"typed {text!r} into {target_window}")


def _install_fake_desktop(windows, active_handle):
    manager = types.SimpleNamespace(
        windows=FakeWindows(windows, active_handle), input=FakeInput()
    )
    runtime = types.ModuleType("desktop.runtime")
    runtime.get_desktop_manager = lambda: manager
    sys.modules["desktop.runtime"] = runtime

    dc = types.ModuleType("desktop_control")
    dc.type_text = lambda text, target_window=0, interval=0.02: (
        manager.input.safe_type(text, target_window=target_window).message
    )
    dc.press_keys = lambda keys: "pressed"
    dc.mouse_click = lambda *a, **k: "clicked"
    dc.move_mouse = lambda *a, **k: "moved"
    dc.mouse_scroll = lambda *a, **k: "scrolled"
    dc.mouse_drag = lambda *a, **k: "dragged"
    sys.modules["desktop_control"] = dc
    return manager


CONSOLE = FakeWindow(1, "cmd.exe - python main.py",
                     class_name="ConsoleWindowClass")
BROWSER = FakeWindow(2, "Edfinity - Homework 4 - Google Chrome")


class ConsoleGuardTests(unittest.TestCase):
    def setUp(self):
        for name in ("desktop.runtime", "desktop_control"):
            sys.modules.pop(name, None)

    def tearDown(self):
        self.setUp()

    def test_typing_while_the_console_is_focused_is_refused(self):
        manager = _install_fake_desktop([CONSOLE, BROWSER], active_handle=1)
        import importlib, ui_task_runner
        importlib.reload(ui_task_runner)

        ok, detail = ui_task_runner._run_step({"action": "type", "text": "5"})
        self.assertFalse(ok)
        self.assertIn("terminal", detail.lower())
        self.assertIn("focus", detail.lower())
        self.assertEqual(manager.input.typed, [], "nothing must reach the console")

    def test_a_focus_step_brings_the_target_forward_and_typing_then_lands(self):
        manager = _install_fake_desktop([CONSOLE, BROWSER], active_handle=1)
        import importlib, ui_task_runner
        importlib.reload(ui_task_runner)

        ok, detail = ui_task_runner._run_step(
            {"action": "focus", "window_contains": "edfinity"}
        )
        self.assertTrue(ok, detail)
        self.assertEqual(manager.windows.focused, [2])

        ok, detail = ui_task_runner._run_step({"action": "type", "text": "5"})
        self.assertTrue(ok, detail)
        self.assertEqual(manager.input.typed, [("5", 2)])

    def test_window_contains_on_the_type_step_focuses_first(self):
        manager = _install_fake_desktop([CONSOLE, BROWSER], active_handle=1)
        import importlib, ui_task_runner
        importlib.reload(ui_task_runner)

        ok, detail = ui_task_runner._run_step(
            {"action": "type", "text": "5", "window_contains": "Chrome"}
        )
        self.assertTrue(ok, detail)
        self.assertEqual(manager.input.typed, [("5", 2)])

    def test_focus_on_a_window_that_does_not_exist_halts_clearly(self):
        _install_fake_desktop([CONSOLE, BROWSER], active_handle=1)
        import importlib, ui_task_runner
        importlib.reload(ui_task_runner)

        ok, detail = ui_task_runner._run_step(
            {"action": "focus", "window_contains": "Photoshop"}
        )
        self.assertFalse(ok)
        self.assertIn("no visible window", detail)

    def test_focus_prefers_the_visible_instance(self):
        hidden = FakeWindow(3, "Edfinity (old tab) - Google Chrome", minimized=True)
        manager = _install_fake_desktop([CONSOLE, hidden, BROWSER], active_handle=1)
        import importlib, ui_task_runner
        importlib.reload(ui_task_runner)

        ui_task_runner._run_step({"action": "focus", "window_contains": "edfinity"})
        self.assertEqual(manager.windows.focused, [2])

    def test_typing_into_a_non_console_window_is_not_blocked(self):
        manager = _install_fake_desktop([CONSOLE, BROWSER], active_handle=2)
        import importlib, ui_task_runner
        importlib.reload(ui_task_runner)

        ok, _ = ui_task_runner._run_step({"action": "type", "text": "5"})
        self.assertTrue(ok)
        self.assertEqual(manager.input.typed, [("5", 2)])

    def test_the_models_own_process_counts_as_console(self):
        import os
        own = FakeWindow(9, "JARVIS shell", class_name="Whatever",
                         process_id=os.getpid())
        _install_fake_desktop([own, BROWSER], active_handle=9)
        import importlib, ui_task_runner
        importlib.reload(ui_task_runner)
        self.assertTrue(ui_task_runner._is_console(own))


if __name__ == "__main__":
    unittest.main()
