"""Cancelable mouse control and focus-verified keyboard entry."""

from __future__ import annotations

from typing import Protocol
import math
import threading
import time

from core import VerificationResult, VerificationStatus

from .models import DesktopResult, new_action_id


class InputBackend(Protocol):
    def screen_size(self) -> tuple[int, int]: ...
    def position(self) -> tuple[int, int]: ...
    def move_to(self, x: int, y: int, duration: float = 0.0) -> None: ...
    def click(self, *, x=None, y=None, button="left", clicks=1) -> None: ...
    def drag_to(self, x: int, y: int, duration: float, button: str) -> None: ...
    def scroll(self, amount: int) -> None: ...
    def write(self, text: str, interval: float = 0.0) -> None: ...
    def press(self, key: str) -> None: ...
    def hotkey(self, *keys: str) -> None: ...
    def release_buttons(self) -> None: ...


class InputController:
    def __init__(self, backend: InputBackend, windows) -> None:
        self.backend = backend
        self.windows = windows
        self._resource_lock = threading.RLock()
        self._cancel = threading.Event()

    def screen_snapshot(self) -> DesktopResult:
        action_id = new_action_id()
        try:
            width, height = self.backend.screen_size()
            x, y = self.backend.position()
            return DesktopResult.success(
                action_id,
                f"Screen is {width} by {height} pixels. Mouse is at {x}, {y}.",
                data={"width": width, "height": height, "cursor_x": x, "cursor_y": y},
            )
        except Exception as exc:
            return DesktopResult.failed(
                action_id,
                "I couldn't read desktop input state.",
                error_code="DISPLAY_OPERATION_FAILED",
                error_details=str(exc),
            )

    def _start(self) -> None:
        self._cancel.clear()

    def _validate_point(self, x: int, y: int) -> None:
        width, height = self.backend.screen_size()
        if not (0 <= x < width and 0 <= y < height):
            raise ValueError(f"Point {x}, {y} is outside the {width}x{height} desktop")

    def move_mouse(self, x: int, y: int, *, duration: float = 0.3) -> DesktopResult:
        action_id = new_action_id()
        with self._resource_lock:
            self._start()
            try:
                self._validate_point(x, y)
                start_x, start_y = self.backend.position()
                steps = max(1, min(60, math.ceil(max(0.0, duration) / 0.03)))
                for step in range(1, steps + 1):
                    if self._cancel.is_set():
                        return DesktopResult.cancelled(action_id, "Mouse movement cancelled.")
                    ratio = step / steps
                    next_x = round(start_x + (x - start_x) * ratio)
                    next_y = round(start_y + (y - start_y) * ratio)
                    self.backend.move_to(next_x, next_y, duration=0)
                    if duration > 0:
                        self._cancel.wait(duration / steps)
                return DesktopResult.success(
                    action_id,
                    f"Moved the mouse to {x}, {y}.",
                    data={"x": x, "y": y},
                )
            except Exception as exc:
                return DesktopResult.failed(
                    action_id,
                    "Couldn't move the mouse.",
                    error_code="WINDOW_OPERATION_FAILED",
                    error_details=str(exc),
                )

    def click(self, *, x: int = -1, y: int = -1, button: str = "left", clicks: int = 1) -> DesktopResult:
        action_id = new_action_id()
        with self._resource_lock:
            self._start()
            if button not in {"left", "middle", "right"}:
                return DesktopResult.failed(action_id, "Unknown mouse button.", error_code="INVALID_ARGUMENT")
            try:
                if x >= 0 or y >= 0:
                    if x < 0 or y < 0:
                        raise ValueError("Both x and y are required for a positioned click")
                    self._validate_point(x, y)
                    self.backend.click(x=x, y=y, button=button, clicks=max(1, clicks))
                    location = f"at {x}, {y}"
                else:
                    self.backend.click(button=button, clicks=max(1, clicks))
                    location = "at the current position"
                return DesktopResult.success(action_id, f"Clicked {location}.")
            except Exception as exc:
                return DesktopResult.failed(action_id, "Couldn't click.", error_code="WINDOW_OPERATION_FAILED", error_details=str(exc))

    def drag(self, start: tuple[int, int], end: tuple[int, int], *, duration: float = 0.4) -> DesktopResult:
        action_id = new_action_id()
        with self._resource_lock:
            self._start()
            try:
                self._validate_point(*start)
                self._validate_point(*end)
                self.backend.move_to(*start, duration=0)
                if self._cancel.is_set():
                    return DesktopResult.cancelled(action_id, "Mouse drag cancelled.")
                self.backend.drag_to(*end, duration=max(0.0, duration), button="left")
                return DesktopResult.success(action_id, f"Dragged from {start} to {end}.")
            except Exception as exc:
                return DesktopResult.failed(action_id, "Couldn't drag.", error_code="WINDOW_OPERATION_FAILED", error_details=str(exc))

    def scroll(self, amount: int) -> DesktopResult:
        action_id = new_action_id()
        with self._resource_lock:
            self._start()
            try:
                self.backend.scroll(int(amount))
                return DesktopResult.success(action_id, f"Scrolled {'up' if amount >= 0 else 'down'}.")
            except Exception as exc:
                return DesktopResult.failed(action_id, "Couldn't scroll.", error_code="WINDOW_OPERATION_FAILED", error_details=str(exc))

    def safe_type(
        self,
        text: str,
        *,
        target_window: int,
        interval: float = 0.02,
        sensitive: bool = False,
    ) -> DesktopResult:
        action_id = new_action_id()
        if target_window <= 0:
            return DesktopResult.failed(
                action_id,
                "Typing was skipped because no verified target window was supplied.",
                error_code="INPUT_TARGET_NOT_VERIFIED",
            )
        with self._resource_lock:
            self._start()
            verification = self.windows.focus_and_verify(target_window)
            if not verification.verified:
                return DesktopResult.failed(
                    action_id,
                    "Typing was skipped because the target window could not be focused and verified.",
                    error_code="INPUT_TARGET_NOT_VERIFIED",
                    data={"target_window": target_window},
                )
            try:
                for character in text:
                    if self._cancel.is_set():
                        return DesktopResult.cancelled(action_id, "Typing cancelled.")
                    if not self.windows.is_active(target_window):
                        return DesktopResult.failed(
                            action_id,
                            "Typing stopped because the active window changed.",
                            error_code="INPUT_TARGET_NOT_VERIFIED",
                            data={"target_window": target_window},
                        )
                    self.backend.write(character, interval=0)
                    if interval > 0:
                        self._cancel.wait(interval)
                final = VerificationResult(
                    VerificationStatus.VERIFIED,
                    self.windows.is_active(target_window),
                    "The target remained active through keyboard entry.",
                    {"target_window": target_window, "characters": len(text)},
                )
                if not final.verified:
                    return DesktopResult.partial(
                        action_id,
                        "Text entry finished, but final focus could not be verified.",
                        data={"target_window": target_window, "characters": len(text)},
                        verification=final,
                        error_code="INPUT_TARGET_NOT_VERIFIED",
                    )
                message = "Typed the requested sensitive text into the verified window." if sensitive else f"Typed {len(text)} characters into the verified window."
                return DesktopResult.success(
                    action_id,
                    message,
                    data={"target_window": target_window, "characters": len(text)},
                    verification=final,
                )
            except Exception as exc:
                return DesktopResult.failed(action_id, "Couldn't type the text.", error_code="WINDOW_OPERATION_FAILED", error_details=str(exc))

    def press_keys(self, keys: tuple[str, ...]) -> DesktopResult:
        action_id = new_action_id()
        if not keys:
            return DesktopResult.failed(action_id, "No keys were given.", error_code="INVALID_ARGUMENT")
        with self._resource_lock:
            self._start()
            try:
                if len(keys) == 1:
                    self.backend.press(keys[0])
                else:
                    self.backend.hotkey(*keys)
                return DesktopResult.success(action_id, f"Pressed {' + '.join(keys)}.")
            except Exception as exc:
                return DesktopResult.failed(action_id, "Couldn't press the requested keys.", error_code="WINDOW_OPERATION_FAILED", error_details=str(exc))

    def cancel(self) -> DesktopResult:
        action_id = new_action_id()
        self._cancel.set()
        try:
            self.backend.release_buttons()
        except Exception:
            pass
        return DesktopResult.success(action_id, "Desktop input cancelled and mouse buttons released.")
