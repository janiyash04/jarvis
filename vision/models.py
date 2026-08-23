"""Typed contracts shared by screen, camera, and visual-analysis paths."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import uuid4


class VisionSource(str, Enum):
    SCREEN = "screen"
    CAMERA = "camera"


class VisionStatus(str, Enum):
    SUCCESS = "success"
    FAILED = "failed"
    PARTIAL = "partial"
    UNKNOWN = "unknown"
    CANCELLED = "cancelled"


class CoordinateSpace(str, Enum):
    PHYSICAL_SCREEN = "physical_screen"
    VIRTUAL_DESKTOP = "virtual_desktop"
    MONITOR_LOCAL = "monitor_local"
    WINDOW_LOCAL = "window_local"
    CAPTURE_FRAME = "capture_frame"
    MODEL_IMAGE = "model_image"
    NORMALIZED = "normalized"
    CAMERA_FRAME = "camera_frame"


class ScreenCaptureMode(str, Enum):
    FULL_DESKTOP = "full_desktop"
    ACTIVE_WINDOW = "active_window"
    REGION = "region"


@dataclass(frozen=True)
class Region:
    """A rectangle whose origin may be negative on a virtual desktop."""

    x: int
    y: int
    width: int
    height: int

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError("Region width and height must be positive")

    @property
    def bbox(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.x + self.width, self.y + self.height)


@dataclass(frozen=True)
class ScreenCaptureRequest:
    mode: ScreenCaptureMode = ScreenCaptureMode.FULL_DESKTOP
    monitor_id: str | None = None
    window_handle: int | None = None
    region: Region | None = None
    include_cursor: bool = False
    exclude_jarvis: bool = True
    max_width: int | None = None
    max_height: int | None = None

    def __post_init__(self) -> None:
        if self.mode is ScreenCaptureMode.REGION and self.region is None:
            raise ValueError("Region capture requires a region")
        if self.max_width is not None and self.max_width <= 0:
            raise ValueError("max_width must be positive")
        if self.max_height is not None and self.max_height <= 0:
            raise ValueError("max_height must be positive")


def new_frame_id() -> str:
    return f"frame_{uuid4().hex}"


@dataclass(frozen=True)
class VisionFrame:
    frame_id: str
    source: VisionSource
    image: Any = field(repr=False, compare=False)
    width: int
    height: int
    format: str
    captured_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    monitor_id: str | None = None
    window_handle: int | None = None
    coordinate_space: CoordinateSpace = CoordinateSpace.CAPTURE_FRAME
    dashboard_excluded: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def size(self) -> tuple[int, int]:
        return (self.width, self.height)


@dataclass(frozen=True)
class VisionResult:
    request_id: str
    status: VisionStatus
    source: VisionSource
    description: str = ""
    text: tuple[Any, ...] = ()
    objects: tuple[Any, ...] = ()
    regions: tuple[Any, ...] = ()
    coordinate_space: CoordinateSpace = CoordinateSpace.CAPTURE_FRAME
    frame_size: tuple[int, int] = (0, 0)
    confidence: float = 0.0
    latency_ms: float = 0.0
    warnings: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be between 0 and 1")
        if self.latency_ms < 0:
            raise ValueError("latency_ms cannot be negative")
