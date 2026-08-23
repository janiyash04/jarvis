"""Screen-capture backend contracts and the Pillow implementation."""

from __future__ import annotations

from typing import Callable, Protocol

from .models import (
    CoordinateSpace,
    Region,
    ScreenCaptureMode,
    ScreenCaptureRequest,
    VisionFrame,
    VisionSource,
    new_frame_id,
)


class ScreenCaptureError(RuntimeError):
    pass


class ScreenCaptureBackend(Protocol):
    def capture(self, request: ScreenCaptureRequest) -> VisionFrame: ...


def active_window_region() -> tuple[int, Region]:
    """Return the foreground HWND and its virtual-desktop bounds on Windows."""
    try:
        import ctypes
        from ctypes import wintypes

        hwnd = int(ctypes.windll.user32.GetForegroundWindow())
        if not hwnd:
            raise ScreenCaptureError("Windows did not report an active window")
        rect = wintypes.RECT()
        if not ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            raise ScreenCaptureError("Windows could not read the active-window bounds")
        return hwnd, Region(
            int(rect.left),
            int(rect.top),
            int(rect.right - rect.left),
            int(rect.bottom - rect.top),
        )
    except ScreenCaptureError:
        raise
    except Exception as exc:
        raise ScreenCaptureError(f"Active-window capture is unavailable: {exc}") from exc


class PillowScreenBackend:
    def __init__(
        self,
        *,
        grabber: Callable[..., object] | None = None,
        active_window: Callable[[], tuple[int, Region]] | None = None,
    ) -> None:
        self._grabber = grabber
        self._active_window = active_window or active_window_region

    def capture(self, request: ScreenCaptureRequest) -> VisionFrame:
        grabber = self._grabber
        if grabber is None:
            try:
                from PIL import ImageGrab
            except Exception as exc:
                raise ScreenCaptureError(f"Pillow screen capture is unavailable: {exc}") from exc
            grabber = ImageGrab.grab

        bbox = None
        origin = (0, 0)
        window_handle = request.window_handle
        coordinate_space = CoordinateSpace.VIRTUAL_DESKTOP
        if request.mode is ScreenCaptureMode.REGION:
            assert request.region is not None
            bbox = request.region.bbox
            origin = (request.region.x, request.region.y)
        elif request.mode is ScreenCaptureMode.ACTIVE_WINDOW:
            detected_handle, region = self._active_window()
            window_handle = window_handle or detected_handle
            bbox = region.bbox
            origin = (region.x, region.y)
            coordinate_space = CoordinateSpace.WINDOW_LOCAL

        try:
            image = grabber(bbox=bbox, all_screens=True)
        except TypeError:
            # Some Pillow versions and deterministic mocks lack all_screens.
            image = grabber(bbox=bbox)
        except Exception as exc:
            raise ScreenCaptureError(f"Screen capture failed: {exc}") from exc

        original_width, original_height = image.size
        if request.max_width or request.max_height:
            max_width = request.max_width or original_width
            max_height = request.max_height or original_height
            if original_width > max_width or original_height > max_height:
                image = image.copy()
                image.thumbnail((max_width, max_height))

        width, height = image.size
        return VisionFrame(
            frame_id=new_frame_id(),
            source=VisionSource.SCREEN,
            image=image,
            width=int(width),
            height=int(height),
            format=str(getattr(image, "format", None) or "RGB"),
            monitor_id=request.monitor_id,
            window_handle=window_handle,
            coordinate_space=coordinate_space,
            metadata={
                "capture_mode": request.mode.value,
                "origin_x": origin[0],
                "origin_y": origin[1],
                "original_width": int(original_width),
                "original_height": int(original_height),
                "include_cursor": request.include_cursor,
                "stored": False,
            },
        )
