"""Typed snapshots for the current JARVIS runtime state."""

from dataclasses import dataclass
from enum import Enum


class LifecycleState(str, Enum):
    STARTING = "starting"
    READY = "ready"
    RUNNING = "running"
    SLEEPING = "sleeping"
    SHUTTING_DOWN = "shutting_down"
    FAILED = "failed"


class UIMode(str, Enum):
    HIDDEN = "hidden"
    MINIMIZED = "minimized"
    ORB = "orb"
    WIDGETS = "widgets"
    FULL_DASHBOARD = "full_dashboard"
    KIOSK = "kiosk"


class VoiceState(str, Enum):
    SLEEPING = "sleeping"
    WAKING = "waking"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    AWAITING_APPROVAL = "awaiting_approval"
    INTERRUPTED = "interrupted"
    MUTED = "muted"
    ERROR = "error"


class VisionState(str, Enum):
    OFF = "off"
    SCREEN_CAPTURE = "screen_capture"
    SCREEN_ANALYSIS = "screen_analysis"
    CAMERA_ONE_SHOT = "camera_one_shot"
    CAMERA_STREAM = "camera_stream"
    GESTURE_CONTROL = "gesture_control"
    ERROR = "error"


class TaskState(str, Enum):
    IDLE = "idle"
    CREATED = "created"
    READY = "ready"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class RuntimeState:
    lifecycle: LifecycleState = LifecycleState.STARTING
    ui_mode: UIMode = UIMode.MINIMIZED
    voice_state: VoiceState = VoiceState.SLEEPING
    vision_state: VisionState = VisionState.OFF
    task_state: TaskState = TaskState.IDLE
    session_id: str | None = None
    request_id: str | None = None
    plan_id: str | None = None
    task_id: str | None = None
    active_project: str | None = None
    version: int = 0

