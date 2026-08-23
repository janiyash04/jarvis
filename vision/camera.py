"""Single-owner camera manager with bounded subscriber queues."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import Enum
from queue import Empty, Full, Queue
from typing import Callable, Protocol
from uuid import uuid4
import os
import threading
import time

from performance.models import MetricName
from performance.runtime import performance_tracker

from .models import (
    CoordinateSpace,
    VisionFrame,
    VisionSource,
    new_frame_id,
)


class CameraError(RuntimeError):
    pass


class CameraBusyError(CameraError):
    pass


class CameraUnavailableError(CameraError):
    pass


class CameraState(str, Enum):
    CLOSED = "closed"
    OPENING = "opening"
    WARMING_UP = "warming_up"
    STREAMING = "streaming"
    ERROR = "error"
    CLOSING = "closing"


class CameraBackend(Protocol):
    selected_index: int | None

    def open(self, camera_index: int | None) -> int: ...

    def read(self) -> object | None: ...

    def close(self) -> None: ...


class OpenCVCameraBackend:
    """The only production class allowed to own ``cv2.VideoCapture``."""

    def __init__(self, *, warmup_frames: int = 5) -> None:
        self._capture = None
        self._warmup_frames = max(1, warmup_frames)
        self.selected_index: int | None = None

    def open(self, camera_index: int | None) -> int:
        import cv2

        configured = os.getenv("GESTURE_CAMERA_INDEX", "").strip()
        if camera_index is None and configured and int(configured) >= 0:
            camera_index = int(configured)
        candidates = [camera_index] if camera_index is not None else [0, 1, 2]
        for index in candidates:
            capture = cv2.VideoCapture(index, getattr(cv2, "CAP_DSHOW", 0))
            if not capture.isOpened():
                capture.release()
                capture = cv2.VideoCapture(index)
            if not capture.isOpened():
                capture.release()
                continue
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            capture.set(cv2.CAP_PROP_FPS, 30)
            valid = None
            for _ in range(self._warmup_frames):
                ok, frame = capture.read()
                if ok and frame is not None:
                    valid = frame
                time.sleep(0.02)
            if valid is not None:
                self._capture = capture
                self._pending_frame = valid
                self.selected_index = int(index)
                print(f"[vision] Using camera index {index}.")
                return int(index)
            capture.release()
        raise CameraUnavailableError(
            "No working webcam returned a frame. Check privacy settings or the camera index."
        )

    def read(self) -> object | None:
        pending = getattr(self, "_pending_frame", None)
        if pending is not None:
            self._pending_frame = None
            return pending
        if self._capture is None:
            return None
        ok, frame = self._capture.read()
        return frame if ok else None

    def close(self) -> None:
        capture = self._capture
        self._capture = None
        self.selected_index = None
        self._pending_frame = None
        if capture is not None:
            capture.release()


@dataclass(frozen=True)
class CameraSession:
    session_id: str
    camera_index: int | None
    started_at: datetime
    frame_rate: float
    active_consumers: frozenset[str]
    state: CameraState


class CameraSubscription:
    def __init__(self, manager: "CameraManager", consumer_id: str, frames: Queue) -> None:
        self._manager = manager
        self.consumer_id = consumer_id
        self._frames = frames
        self._closed = False

    def next_frame(self, timeout: float = 2.0) -> VisionFrame:
        if self._closed:
            raise CameraError("Camera subscription is closed")
        try:
            return self._frames.get(timeout=max(0.0, timeout))
        except Empty as exc:
            error = self._manager.last_error
            if error:
                raise CameraUnavailableError(error) from exc
            raise TimeoutError("Timed out waiting for a camera frame") from exc

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._manager.unsubscribe(self.consumer_id)

    def __enter__(self) -> "CameraSubscription":
        return self

    def __exit__(self, exc_type, exc, traceback) -> bool:
        self.close()
        return False


class CameraManager:
    """Own exactly one backend session and distribute its frames in memory."""

    def __init__(
        self,
        backend: CameraBackend | None = None,
        *,
        frame_rate: float = 30.0,
        on_consumers_changed: Callable[[frozenset[str]], None] | None = None,
    ) -> None:
        self._backend = backend or OpenCVCameraBackend()
        self._frame_rate = max(1.0, frame_rate)
        self._on_consumers_changed = on_consumers_changed
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._subscribers: dict[str, Queue] = {}
        self._latest: VisionFrame | None = None
        self._state = CameraState.CLOSED
        self._camera_index: int | None = None
        self._requested_index: int | None = None
        self._session_id: str | None = None
        self._started_at: datetime | None = None
        self._last_error: str | None = None

    @property
    def last_error(self) -> str | None:
        with self._lock:
            return self._last_error

    @property
    def state(self) -> CameraState:
        with self._lock:
            return self._state

    @property
    def latest_frame(self) -> VisionFrame | None:
        with self._lock:
            return self._latest

    def active_consumers(self) -> frozenset[str]:
        with self._lock:
            return frozenset(self._subscribers)

    def set_consumer_listener(
        self,
        listener: Callable[[frozenset[str]], None] | None,
    ) -> None:
        with self._lock:
            self._on_consumers_changed = listener

    def session(self) -> CameraSession | None:
        with self._lock:
            if self._session_id is None or self._started_at is None:
                return None
            return CameraSession(
                self._session_id,
                self._camera_index,
                self._started_at,
                self._frame_rate,
                frozenset(self._subscribers),
                self._state,
            )

    def _notify_consumers(self, consumers: frozenset[str]) -> None:
        with self._lock:
            listener = self._on_consumers_changed
        if listener is not None:
            try:
                listener(consumers)
            except Exception:
                pass

    def subscribe(
        self,
        consumer_id: str,
        *,
        camera_index: int | None = None,
        queue_size: int = 2,
    ) -> CameraSubscription:
        if not consumer_id.strip():
            raise ValueError("consumer_id is required")
        if queue_size <= 0:
            raise ValueError("queue_size must be positive")
        with self._lock:
            if consumer_id in self._subscribers:
                raise CameraBusyError(f"Camera consumer already subscribed: {consumer_id}")
            active_index = self._camera_index
            if (
                self._thread is not None
                and self._thread.is_alive()
                and camera_index is not None
                and active_index is not None
                and camera_index != active_index
            ):
                raise CameraBusyError(
                    f"Camera {active_index} is already active; cannot also open camera {camera_index}"
                )
            frames: Queue = Queue(maxsize=queue_size)
            self._subscribers[consumer_id] = frames
            if self._latest is not None:
                frames.put_nowait(self._latest)
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._last_error = None
                self._state = CameraState.OPENING
                self._requested_index = camera_index
                self._session_id = f"camera_{uuid4().hex}"
                self._started_at = datetime.now(timezone.utc)
                self._thread = threading.Thread(
                    target=self._capture_loop,
                    name="jarvis-camera-manager",
                    daemon=True,
                )
                self._thread.start()
            consumers = frozenset(self._subscribers)
        self._notify_consumers(consumers)
        return CameraSubscription(self, consumer_id, frames)

    def unsubscribe(self, consumer_id: str) -> None:
        thread = None
        with self._lock:
            self._subscribers.pop(consumer_id, None)
            consumers = frozenset(self._subscribers)
            if not consumers and self._thread is not None:
                self._state = CameraState.CLOSING
                self._stop.set()
                thread = self._thread
        self._notify_consumers(consumers)
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def capture_one(
        self,
        *,
        camera_index: int | None = None,
        timeout: float = 3.0,
    ) -> VisionFrame:
        with self._lock:
            active = bool(self._subscribers and self._latest is not None)
            latest = self._latest
            active_index = self._camera_index
        if active and latest is not None:
            if camera_index is not None and active_index is not None and camera_index != active_index:
                raise CameraBusyError(
                    f"Camera {active_index} is streaming; requested camera {camera_index}"
                )
            return replace(
                latest,
                metadata={**latest.metadata, "reused_stream": True},
            )

        consumer_id = f"one_shot_{uuid4().hex}"
        subscription = self.subscribe(
            consumer_id,
            camera_index=camera_index,
            queue_size=1,
        )
        try:
            frame = subscription.next_frame(timeout=timeout)
            return replace(
                frame,
                metadata={**frame.metadata, "reused_stream": False},
            )
        finally:
            subscription.close()

    def stop(self) -> None:
        with self._lock:
            consumers = tuple(self._subscribers)
        for consumer in consumers:
            self.unsubscribe(consumer)

    def _capture_loop(self) -> None:
        interval = 1.0 / self._frame_rate
        rate_started = time.monotonic()
        rate_frames = 0
        try:
            selected = self._backend.open(self._requested_index)
            with self._lock:
                self._camera_index = selected
                self._state = CameraState.STREAMING
            failures = 0
            while not self._stop.is_set():
                started = time.monotonic()
                image = self._backend.read()
                if image is None:
                    failures += 1
                    if failures >= 100:
                        raise CameraUnavailableError("Camera stopped delivering frames")
                    time.sleep(min(interval, 0.02))
                    continue
                failures = 0
                rate_frames += 1
                if rate_frames >= 30:
                    rate_elapsed = time.monotonic() - rate_started
                    if rate_elapsed > 0:
                        performance_tracker.record(
                            MetricName.CAMERA,
                            rate_frames / rate_elapsed,
                            unit="fps",
                            tags={"operation": "stream"},
                        )
                    rate_started = time.monotonic()
                    rate_frames = 0
                frame = self._make_frame(image, selected)
                with self._lock:
                    self._latest = frame
                    queues = tuple(self._subscribers.values())
                for frames in queues:
                    try:
                        frames.put_nowait(frame)
                    except Full:
                        try:
                            frames.get_nowait()
                        except Empty:
                            pass
                        try:
                            frames.put_nowait(frame)
                        except Full:
                            pass
                elapsed = time.monotonic() - started
                if elapsed < interval:
                    self._stop.wait(interval - elapsed)
        except Exception as exc:
            with self._lock:
                self._last_error = str(exc)
                self._state = CameraState.ERROR
        finally:
            try:
                self._backend.close()
            finally:
                with self._lock:
                    self._thread = None
                    self._camera_index = None
                    self._requested_index = None
                    self._latest = None
                    self._session_id = None
                    self._started_at = None
                    if self._state is not CameraState.ERROR:
                        self._state = CameraState.CLOSED

    @staticmethod
    def _make_frame(image: object, camera_index: int) -> VisionFrame:
        shape = getattr(image, "shape", None)
        if shape is not None and len(shape) >= 2:
            height, width = int(shape[0]), int(shape[1])
        elif hasattr(image, "size"):
            width, height = image.size
        else:
            raise CameraError("Camera backend returned an image without dimensions")
        return VisionFrame(
            frame_id=new_frame_id(),
            source=VisionSource.CAMERA,
            image=image,
            width=int(width),
            height=int(height),
            format="BGR",
            coordinate_space=CoordinateSpace.CAMERA_FRAME,
            metadata={"camera_index": camera_index, "stored": False},
        )
