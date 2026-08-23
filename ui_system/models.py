"""Provider-neutral UI, monitor, orb, and widget state models."""

from dataclasses import asdict, dataclass, field
from enum import Enum


class WidgetLifecycle(str, Enum):
    REGISTERED = "registered"
    OPENING = "opening"
    OPEN = "open"
    UPDATING = "updating"
    MINIMIZED = "minimized"
    CLOSING = "closing"
    CLOSED = "closed"
    ERROR = "error"


@dataclass(frozen=True)
class MonitorInfo:
    monitor_id: str
    bounds: tuple[int, int, int, int]
    work_area: tuple[int, int, int, int]
    primary: bool = False
    scale: float = 1.0

    def place_orb(self, corner: str, size: int, *, margin: int = 16) -> tuple[int, int]:
        x, y, width, height = self.work_area
        left = x + margin
        right = x + width - size - margin
        top = y + margin
        bottom = y + height - size - margin
        return (
            left if "left" in corner else right,
            top if "top" in corner else bottom,
        )


@dataclass(frozen=True)
class UISettings:
    reduced_motion: bool = False
    animation_intensity: float = 1.0
    orb_corner: str = "bottom-right"
    orb_size: int = 300
    dashboard_monitor: str = "primary"
    widget_monitor: str = "primary"
    theme: str = "hud-dark"

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class OrbState:
    visible: bool = False
    corner: str = "bottom-right"
    size: int = 300
    topmost: bool = True
    click_through: bool = False
    voice_state: str = "idle"
    monitor_id: str | None = None


@dataclass(frozen=True)
class WidgetDefinition:
    widget_type: str
    title: str
    default_size: tuple[int, int]
    minimum_size: tuple[int, int] = (220, 120)
    maximum_size: tuple[int, int] = (1200, 900)
    live: bool = False
    detachable: bool = True
    permissions: tuple[str, ...] = ()


@dataclass(frozen=True)
class WidgetState:
    widget_id: str
    widget_type: str
    lifecycle: WidgetLifecycle
    bounds: tuple[int, int, int, int]
    monitor_id: str | None = None
    topmost: bool = True
    data_source: str | None = None
    metadata: dict[str, object] = field(default_factory=dict)
