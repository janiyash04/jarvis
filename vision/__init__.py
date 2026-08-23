"""Unified screen and camera vision subsystem."""

from .camera import (
    CameraBusyError,
    CameraError,
    CameraManager,
    CameraSession,
    CameraState,
    CameraSubscription,
    CameraUnavailableError,
    OpenCVCameraBackend,
)
from .capture_safe import CaptureSafeUIToken, CaptureUIState, DashboardCaptureUI
from .coordinates import CoordinateTransform
from .manager import VisionManager
from .models import (
    CoordinateSpace,
    Region,
    ScreenCaptureMode,
    ScreenCaptureRequest,
    VisionFrame,
    VisionResult,
    VisionSource,
    VisionStatus,
)
from .screen import PillowScreenBackend, ScreenCaptureBackend, ScreenCaptureError

__all__ = [
    "CameraBusyError",
    "CameraError",
    "CameraManager",
    "CameraSession",
    "CameraState",
    "CameraSubscription",
    "CameraUnavailableError",
    "CaptureSafeUIToken",
    "CaptureUIState",
    "CoordinateSpace",
    "CoordinateTransform",
    "DashboardCaptureUI",
    "OpenCVCameraBackend",
    "PillowScreenBackend",
    "Region",
    "ScreenCaptureBackend",
    "ScreenCaptureError",
    "ScreenCaptureMode",
    "ScreenCaptureRequest",
    "VisionFrame",
    "VisionManager",
    "VisionResult",
    "VisionSource",
    "VisionStatus",
]
