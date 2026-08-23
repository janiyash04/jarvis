"""Typed inputs for action verification."""

from dataclasses import dataclass, field
from enum import Enum


class VerificationKind(str, Enum):
    PROCESS = "process"
    URL = "url"
    DASHBOARD = "dashboard"
    CAMERA = "camera"
    FILE = "file"
    CLIPBOARD = "clipboard"
    WINDOW_FOCUS = "window_focus"
    VISUAL = "visual"


@dataclass(frozen=True)
class VerificationRequest:
    kind: VerificationKind
    expected: object
    observed: object = None
    context: dict[str, object] = field(default_factory=dict)
