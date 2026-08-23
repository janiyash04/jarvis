"""Shared runtime contracts for JARVIS OS."""

from .ids import new_plan_id, new_request_id, new_session_id, new_task_id
from .result import Result, ResultStatus, VerificationResult, VerificationStatus
from .state_manager import InvalidStateTransition, StateManager
from .state_models import (
    LifecycleState,
    RuntimeState,
    TaskState,
    UIMode,
    VisionState,
    VoiceState,
)

__all__ = [
    "InvalidStateTransition",
    "LifecycleState",
    "Result",
    "ResultStatus",
    "RuntimeState",
    "StateManager",
    "TaskState",
    "UIMode",
    "VerificationResult",
    "VerificationStatus",
    "VisionState",
    "VoiceState",
    "new_plan_id",
    "new_request_id",
    "new_session_id",
    "new_task_id",
]

