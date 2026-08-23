import time
import unittest

from core import RuntimeState, StateManager, UIMode, VisionState
from vision import (
    CameraBusyError,
    CameraManager,
    CoordinateSpace,
    CoordinateTransform,
    PillowScreenBackend,
    Region,
    ScreenCaptureMode,
    ScreenCaptureRequest,
    ScreenCaptureError,
    VisionManager,
    VisionResult,
    VisionSource,
    VisionStatus,
)
from vision.mocks import MockCameraBackend, MockCaptureUI, MockImage, MockScreenBackend


class _FakePillowImage:
    def __init__(self, size=(800, 600)):
        self.size = size
        self.format = "PNG"

    def copy(self):
        return _FakePillowImage(self.size)

    def thumbnail(self, maximum):
        self.size = (min(self.size[0], maximum[0]), min(self.size[1], maximum[1]))


class VisionModelTests(unittest.TestCase):
    def test_result_and_region_validate_contracts(self):
        result = VisionResult(
            request_id="request_1",
            status=VisionStatus.SUCCESS,
            source=VisionSource.SCREEN,
            confidence=0.9,
            frame_size=(1280, 720),
        )
        self.assertEqual(result.frame_size, (1280, 720))
        self.assertEqual(Region(-100, 20, 50, 40).bbox, (-100, 20, -50, 60))
        with self.assertRaises(ValueError):
            Region(0, 0, 0, 20)
        with self.assertRaises(ValueError):
            VisionResult(
                request_id="request_2",
                status=VisionStatus.SUCCESS,
                source=VisionSource.CAMERA,
                confidence=1.1,
            )

    def test_coordinate_transform_scales_and_offsets_negative_monitor(self):
        transform = CoordinateTransform.between_frames(
            source_size=(1280, 720),
            target_size=(2560, 1440),
            target_origin=(-2560, 0),
        )
        self.assertEqual(transform.point(640, 360), (-1280, 720))
        mapped = transform.region(Region(0, 0, 100, 50))
        self.assertEqual(mapped, Region(-2560, 0, 200, 100))


class ScreenVisionTests(unittest.TestCase):
    def test_full_dashboard_is_excluded_and_exact_mode_is_restored(self):
        ui = MockCaptureUI(mode="full_dashboard")
        backend = MockScreenBackend()
        state = StateManager(RuntimeState(ui_mode=UIMode.FULL_DASHBOARD))
        manager = VisionManager(
            screen_backend=backend,
            capture_ui=ui,
            state_manager=state,
            redraw_delay=0,
        )
        frame = manager.capture_screen()
        self.assertTrue(frame.dashboard_excluded)
        self.assertTrue(frame.metadata["ui_state_restored"])
        self.assertEqual(ui.exclusions, 1)
        self.assertEqual(ui.current.mode, "full_dashboard")
        self.assertEqual(state.snapshot().vision_state, VisionState.OFF)

    def test_minimized_dashboard_remains_minimized_without_restore(self):
        ui = MockCaptureUI(mode="minimized")
        manager = VisionManager(
            screen_backend=MockScreenBackend(),
            capture_ui=ui,
            redraw_delay=0,
        )
        frame = manager.capture_screen()
        self.assertTrue(frame.dashboard_excluded)
        self.assertEqual(ui.exclusions, 0)
        self.assertEqual(ui.restores, [])
        self.assertEqual(ui.current.mode, "minimized")

    def test_capture_can_explicitly_include_dashboard(self):
        ui = MockCaptureUI(mode="full_dashboard")
        manager = VisionManager(
            screen_backend=MockScreenBackend(),
            capture_ui=ui,
            redraw_delay=0,
        )
        frame = manager.capture_screen(ScreenCaptureRequest(exclude_jarvis=False))
        self.assertFalse(frame.dashboard_excluded)
        self.assertEqual(ui.exclusions, 0)

    def test_capture_fails_closed_when_dashboard_cannot_be_excluded(self):
        ui = MockCaptureUI(mode="full_dashboard")
        ui.exclude = lambda: False
        backend = MockScreenBackend()
        manager = VisionManager(
            screen_backend=backend,
            capture_ui=ui,
            redraw_delay=0,
        )
        with self.assertRaises(ScreenCaptureError):
            manager.capture_screen()
        self.assertEqual(backend.requests, [])

    def test_active_window_capture_uses_window_bounds(self):
        calls = []

        def grabber(**kwargs):
            calls.append(kwargs)
            return _FakePillowImage((500, 400))

        backend = PillowScreenBackend(
            grabber=grabber,
            active_window=lambda: (99, Region(-500, 10, 500, 400)),
        )
        frame = backend.capture(
            ScreenCaptureRequest(mode=ScreenCaptureMode.ACTIVE_WINDOW)
        )
        self.assertEqual(calls[0]["bbox"], (-500, 10, 0, 410))
        self.assertEqual(frame.window_handle, 99)
        self.assertEqual(frame.coordinate_space, CoordinateSpace.WINDOW_LOCAL)
        self.assertEqual(frame.metadata["origin_x"], -500)

    def test_region_capture_and_resize_are_forwarded_to_backend(self):
        calls = []

        def grabber(**kwargs):
            calls.append(kwargs)
            return _FakePillowImage((600, 400))

        backend = PillowScreenBackend(grabber=grabber)
        frame = backend.capture(
            ScreenCaptureRequest(
                mode=ScreenCaptureMode.REGION,
                region=Region(10, 20, 600, 400),
                max_width=300,
                max_height=200,
            )
        )
        self.assertEqual(calls[0]["bbox"], (10, 20, 610, 420))
        self.assertEqual(frame.size, (300, 200))


class CameraManagerTests(unittest.TestCase):
    def test_one_shot_opens_once_and_releases_when_unshared(self):
        backend = MockCameraBackend(read_delay=0)
        manager = CameraManager(backend, frame_rate=120)
        frame = manager.capture_one(camera_index=0, timeout=1)
        self.assertEqual(frame.source, VisionSource.CAMERA)
        self.assertFalse(frame.metadata["reused_stream"])
        self.assertEqual(backend.open_count, 1)
        self.assertEqual(backend.close_count, 1)
        self.assertEqual(manager.active_consumers(), frozenset())

    def test_live_consumers_and_one_shot_reuse_one_device_session(self):
        backend = MockCameraBackend(read_delay=0.002)
        manager = CameraManager(backend, frame_rate=120)
        preview = manager.subscribe("live_dashboard_feed", camera_index=0)
        preview.next_frame(timeout=1)
        gesture = manager.subscribe("gesture_control", camera_index=0)
        gesture.next_frame(timeout=1)
        one_shot = manager.capture_one(camera_index=0, timeout=1)

        self.assertTrue(one_shot.metadata["reused_stream"])
        self.assertEqual(backend.open_count, 1)
        preview.close()
        self.assertEqual(backend.close_count, 0)
        gesture.close()
        self.assertEqual(backend.close_count, 1)

    def test_conflicting_camera_index_is_rejected_without_second_open(self):
        backend = MockCameraBackend(read_delay=0.002)
        manager = CameraManager(backend, frame_rate=120)
        first = manager.subscribe("preview", camera_index=0)
        first.next_frame(timeout=1)
        with self.assertRaises(CameraBusyError):
            manager.subscribe("other", camera_index=1)
        self.assertEqual(backend.open_count, 1)
        first.close()

    def test_subscriber_queue_is_bounded_and_keeps_recent_frames(self):
        backend = MockCameraBackend(
            [MockImage(payload="a"), MockImage(payload="b")],
            read_delay=0,
        )
        manager = CameraManager(backend, frame_rate=240)
        subscription = manager.subscribe("slow", queue_size=1)
        time.sleep(0.03)
        self.assertLessEqual(subscription._frames.qsize(), 1)
        self.assertIsNotNone(subscription.next_frame(timeout=1))
        subscription.close()

    def test_camera_consumers_update_runtime_vision_state(self):
        backend = MockCameraBackend(read_delay=0.002)
        state = StateManager()
        manager = VisionManager(
            camera_manager=CameraManager(backend, frame_rate=120),
            state_manager=state,
            capture_ui=MockCaptureUI(),
        )
        preview = manager.camera.subscribe("live_dashboard_feed")
        preview.next_frame(timeout=1)
        self.assertEqual(state.snapshot().vision_state, VisionState.CAMERA_STREAM)
        gesture = manager.camera.subscribe("gesture_control")
        gesture.next_frame(timeout=1)
        self.assertEqual(state.snapshot().vision_state, VisionState.GESTURE_CONTROL)
        gesture.close()
        self.assertEqual(state.snapshot().vision_state, VisionState.CAMERA_STREAM)
        preview.close()
        self.assertEqual(state.snapshot().vision_state, VisionState.OFF)


if __name__ == "__main__":
    unittest.main()
