"""Process-wide vision manager used by legacy tool entry points."""

from __future__ import annotations

from core import StateManager

from .camera import CameraManager
from .capture_safe import CaptureUI
from .manager import VisionManager
from .screen import ScreenCaptureBackend


_manager: VisionManager | None = None


def configure_vision_manager(
    *,
    state_manager: StateManager | None = None,
    screen_backend: ScreenCaptureBackend | None = None,
    camera_manager: CameraManager | None = None,
    capture_ui: CaptureUI | None = None,
) -> VisionManager:
    global _manager
    if _manager is not None:
        _manager.stop()
    _manager = VisionManager(
        state_manager=state_manager,
        screen_backend=screen_backend,
        camera_manager=camera_manager,
        capture_ui=capture_ui,
    )
    return _manager


def get_vision_manager() -> VisionManager:
    global _manager
    if _manager is None:
        _manager = VisionManager()
    return _manager
