"""Deterministic vision backends for tests without monitor or camera hardware."""

from __future__ import annotations

from dataclasses import dataclass
import threading
import time

from .models import (
    CoordinateSpace,
    ScreenCaptureRequest,
    VisionFrame,
    VisionSource,
    new_frame_id,
)


@dataclass
class MockImage:
    width: int = 640
    height: int = 480
    payload: object = None

    @property
    def shape(self) -> tuple[int, int, int]:
        return (self.height, self.width, 3)

    @property
    def size(self) -> tuple[int, int]:
        return (self.width, self.height)

    def copy(self) -> "MockImage":
        return MockImage(self.width, self.height, self.payload)


class MockScreenBackend:
    def __init__(self, image: MockImage | None = None) -> None:
        self.image = image or MockImage(1280, 720, "screen")
        self.requests: list[ScreenCaptureRequest] = []

    def capture(self, request: ScreenCaptureRequest) -> VisionFrame:
        self.requests.append(request)
        return VisionFrame(
            frame_id=new_frame_id(),
            source=VisionSource.SCREEN,
            image=self.image.copy(),
            width=self.image.width,
            height=self.image.height,
            format="RGB",
            coordinate_space=CoordinateSpace.CAPTURE_FRAME,
            metadata={"capture_mode": request.mode.value, "stored": False},
        )


class MockCameraBackend:
    def __init__(self, frames: list[MockImage] | None = None, *, read_delay: float = 0.001) -> None:
        self.frames = frames or [MockImage(payload="camera")]
        self.read_delay = read_delay
        self.open_count = 0
        self.close_count = 0
        self.read_count = 0
        self.selected_index: int | None = None
        self.fail_open = False
        self._opened = False
        self._lock = threading.Lock()

    def open(self, camera_index: int | None) -> int:
        with self._lock:
            self.open_count += 1
            if self.fail_open:
                raise RuntimeError("mock camera unavailable")
            self.selected_index = 0 if camera_index is None else camera_index
            self._opened = True
            return self.selected_index

    def read(self) -> MockImage | None:
        if self.read_delay:
            time.sleep(self.read_delay)
        with self._lock:
            if not self._opened:
                return None
            frame = self.frames[self.read_count % len(self.frames)].copy()
            self.read_count += 1
            return frame

    def close(self) -> None:
        with self._lock:
            if self._opened:
                self.close_count += 1
            self._opened = False
            self.selected_index = None


class MockCaptureUI:
    def __init__(self, *, attached: bool = True, mode: str = "minimized") -> None:
        from .capture_safe import CaptureUIState

        self.current = CaptureUIState(attached, mode)
        self.exclusions = 0
        self.restores: list[CaptureUIState] = []

    def snapshot(self):
        return self.current

    def exclude(self) -> bool:
        from .capture_safe import CaptureUIState

        self.exclusions += 1
        self.current = CaptureUIState(self.current.attached, "hidden")
        return True

    def restore(self, state) -> None:
        self.restores.append(state)
        self.current = state
