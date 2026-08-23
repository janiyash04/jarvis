"""Coordinator for request-driven screen and shared-camera capture."""

from dataclasses import replace

from core import StateManager, VisionState
from performance.models import MetricName
from performance.runtime import performance_tracker

from .camera import CameraManager
from .capture_safe import CaptureSafeUIToken, CaptureUI, DashboardCaptureUI
from .models import ScreenCaptureRequest, VisionFrame
from .screen import PillowScreenBackend, ScreenCaptureBackend, ScreenCaptureError


class VisionManager:
    def __init__(
        self,
        *,
        screen_backend: ScreenCaptureBackend | None = None,
        camera_manager: CameraManager | None = None,
        capture_ui: CaptureUI | None = None,
        state_manager: StateManager | None = None,
        redraw_delay: float = 0.20,
    ) -> None:
        self.screen = screen_backend or PillowScreenBackend()
        self._state = state_manager
        self._capture_ui = capture_ui or DashboardCaptureUI()
        self._redraw_delay = redraw_delay
        if camera_manager is None:
            camera_manager = CameraManager(on_consumers_changed=self._camera_consumers_changed)
        else:
            camera_manager.set_consumer_listener(self._camera_consumers_changed)
        self.camera = camera_manager

    def _set_state(self, state: VisionState, reason: str) -> None:
        if self._state is not None:
            self._state.set_vision_state(state, reason=reason)

    def _camera_consumers_changed(self, consumers: frozenset[str]) -> None:
        if not consumers:
            self._set_state(VisionState.OFF, "camera_consumers_stopped")
        elif any("gesture" in consumer for consumer in consumers):
            self._set_state(VisionState.GESTURE_CONTROL, "gesture_camera_subscribed")
        elif any("one_shot" in consumer for consumer in consumers):
            self._set_state(VisionState.CAMERA_ONE_SHOT, "camera_one_shot_started")
        else:
            self._set_state(VisionState.CAMERA_STREAM, "camera_stream_started")

    def capture_screen(self, request: ScreenCaptureRequest | None = None) -> VisionFrame:
        request = request or ScreenCaptureRequest()
        self._set_state(VisionState.SCREEN_CAPTURE, "screen_capture_started")
        try:
            with performance_tracker.timer(
                MetricName.CAPTURE, tags={"mode": request.mode.value}
            ):
                with CaptureSafeUIToken(
                    self._capture_ui,
                    exclude_jarvis=request.exclude_jarvis,
                    redraw_delay=self._redraw_delay,
                ) as token:
                    if request.exclude_jarvis and not token.dashboard_excluded:
                        raise ScreenCaptureError(
                            "JARVIS could not be excluded, so the screenshot was not taken"
                        )
                    frame = self.screen.capture(request)
            return replace(
                frame,
                dashboard_excluded=token.dashboard_excluded,
                metadata={
                    **frame.metadata,
                    "dashboard_excluded": token.dashboard_excluded,
                    "ui_state_restored": token.restored or not token.changed_ui,
                    "stored": False,
                },
            )
        finally:
            self._set_state(VisionState.OFF, "screen_capture_finished")

    def capture_camera(
        self,
        *,
        camera_index: int | None = None,
        timeout: float = 3.0,
    ) -> VisionFrame:
        with performance_tracker.timer(MetricName.CAMERA, tags={"operation": "one_shot"}):
            return self.camera.capture_one(camera_index=camera_index, timeout=timeout)

    def stop(self) -> None:
        self.camera.stop()
        self._set_state(VisionState.OFF, "vision_stopped")
