"""
Camera gesture control -- 2026-07-10 "combined Jarvis" pass. Ported from
jarvis-v3/backend/app/tools/gesture.py (written against MediaPipe's current
Tasks API, mediapipe 0.10.35) into a standalone v1 module: the v3 version's
preferences-table calibration became env-overridable constants, and its
async tool handlers became plain sync functions for Gemini's automatic
function calling.

What it does (same as Huw Prosser's demos): your hand in front of the
webcam drives the cursor; pinching thumb+index clicks -- and a HELD pinch
while moving is a real grab-and-drag, so you can literally grab and move
things on screen; extending index+middle (ring+pinky curled) and moving
the hand vertically scrolls.

Runs as a background thread started/stopped on request (never
automatically -- the webcam only turns on when asked). Requires three
packages not in the original v1 install:
    pip install mediapipe opencv-python pyautogui
plus a one-time ~7.5MB hand-landmark model download on first start.
Everything degrades to a clear spoken error message if any of that is
missing.

HONESTY NOTE (inherited from v3): this code matched MediaPipe's installed
API when written, but has never been run against a live webcam. The scroll
gesture heuristic has the least real-world testing. Report anything odd.
"""

import os
import threading
import time
from pathlib import Path

_MODEL_URL = "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task"
_MODEL_PATH = Path(__file__).parent / "hand_landmarker.task"

PINCH_THRESHOLD = float(os.getenv("GESTURE_PINCH_THRESHOLD", "0.05"))
SMOOTHING = float(os.getenv("GESTURE_SMOOTHING", "0.5"))          # 0 raw/jittery .. 0.95 smooth/laggy
SCROLL_SENSITIVITY = float(os.getenv("GESTURE_SCROLL_SENSITIVITY", "400"))
CAMERA_INDEX = int(os.getenv("GESTURE_CAMERA_INDEX", "-1"))       # -1 = auto-detect (try 0, 1, 2)


class _SharedCameraCapture:
    """Small VideoCapture-compatible facade backed by the shared frame queue."""

    def __init__(self, subscription, first_frame) -> None:
        self._subscription = subscription
        self._first_frame = first_frame
        self._released = False

    def read(self):
        if self._released:
            return False, None
        try:
            wrapped = self._first_frame
            if wrapped is not None:
                self._first_frame = None
            else:
                wrapped = self._subscription.next_frame(timeout=1.0)
            image = wrapped.image
            return True, image.copy() if hasattr(image, "copy") else image
        except Exception:
            return False, None

    def release(self) -> None:
        if not self._released:
            self._released = True
            self._subscription.close()


def _open_camera(consumer_id: str = "gesture_control"):
    """Subscribe to the one Camera Manager instead of opening a second device."""
    from vision.runtime import get_vision_manager

    camera_index = CAMERA_INDEX if CAMERA_INDEX >= 0 else None
    subscription = None  # 2026-07-15: predefine so the except block can't NameError if subscribe() itself raised
    try:
        subscription = get_vision_manager().camera.subscribe(
            consumer_id,
            camera_index=camera_index,
            queue_size=2,
        )
        first_frame = subscription.next_frame(timeout=3.0)
        return _SharedCameraCapture(subscription, first_frame)
    except Exception as exc:
        if subscription is not None:
            try:
                subscription.close()
            except Exception:
                pass
        print(f"[gesture] Shared camera unavailable: {exc}")
        return None


def _ensure_model_downloaded() -> str:
    if _MODEL_PATH.exists():
        return str(_MODEL_PATH)
    print("[gesture] Downloading MediaPipe hand landmark model (one-time, ~7.5MB)...")
    import requests
    resp = requests.get(_MODEL_URL, timeout=60)
    resp.raise_for_status()
    _MODEL_PATH.write_bytes(resp.content)
    return str(_MODEL_PATH)


class _GestureService:
    def __init__(self) -> None:
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()

    def _build_detector(self):
        import mediapipe as mp
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision as mp_vision

        model_path = _ensure_model_downloaded()
        options = mp_vision.HandLandmarkerOptions(
            base_options=mp_python.BaseOptions(model_asset_path=model_path),
            running_mode=mp_vision.RunningMode.VIDEO,
            num_hands=1,
            min_hand_detection_confidence=0.6,
            min_tracking_confidence=0.5,
        )
        return mp.Image, mp.ImageFormat, mp_vision.HandLandmarker.create_from_options(options)

    def start(self) -> str:
        if self._thread and self._thread.is_alive():
            return "Gesture control is already running."
        try:
            import cv2  # noqa: F401
            import pyautogui  # noqa: F401
            import mediapipe  # noqa: F401
        except ImportError as e:
            return (
                f"Gesture control needs a package that isn't installed ({e.name}). "
                "Run: pip install mediapipe opencv-python pyautogui"
            )
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return (
            "Gesture control started -- point with your index finger to move the cursor. "
            "Tap thumb and index together for a click. Close your fist to grab and hold, "
            "move the fist to drag, open your hand to release. "
            "Extend index and middle finger and move up or down to scroll."
        )

    def stop(self) -> str:
        if not (self._thread and self._thread.is_alive()):
            return "Gesture control wasn't running."
        self._stop_event.set()
        return "Gesture control stopped."

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    @staticmethod
    def _dist(a, b) -> float:
        return ((a.x - b.x) ** 2 + (a.y - b.y) ** 2) ** 0.5

    @classmethod
    def _fingers_extended(cls, landmarks):
        """2026-07-10 accuracy rewrite (real-hardware feedback: grab/click
        unreliable). The old check compared fingertip y to knuckle y, which
        breaks the moment the hand tilts. This one is orientation- and
        distance-invariant: a finger is extended when its fingertip is
        meaningfully farther from the wrist than its knuckle is -- curled
        fingertips fold back toward the palm, so their wrist-distance drops
        to about the knuckle's. Ratio threshold 1.3 splits the two states
        cleanly regardless of hand angle or distance from the camera."""
        wrist = landmarks[0]

        def extended(tip_idx: int, mcp_idx: int) -> bool:
            return cls._dist(landmarks[tip_idx], wrist) > 1.3 * cls._dist(landmarks[mcp_idx], wrist)

        return (
            extended(8, 5),   # index
            extended(12, 9),  # middle
            extended(16, 13), # ring
            extended(20, 17), # pinky
        )

    def _run(self) -> None:
        import cv2
        import pyautogui
        pyautogui.FAILSAFE = False  # gesture control intentionally drives the mouse near screen edges

        try:
            mp_image_cls, mp_image_format, detector = self._build_detector()
        except Exception as e:
            print(f"[gesture] Couldn't set up the MediaPipe hand landmarker: {e}")
            return

        cap = _open_camera("gesture_control")
        if cap is None:
            print("[gesture] No working webcam found on indices 0-2. If your camera shows up elsewhere, set GESTURE_CAMERA_INDEX in .env.")
            return
        screen_w, screen_h = pyautogui.size()
        smoothing = min(max(SMOOTHING, 0.0), 0.95)
        scroll_sensitivity = max(SCROLL_SENSITIVITY, 50.0)

        frame_ms = 0
        smoothed_x, smoothed_y = None, None
        # 2026-07-10 regesture (user direction after live testing): fist =
        # grab/hold (drag while moving), thumb+index pinch = single click.
        is_grabbing = False      # fist held -> mouse button held
        grab_anchor = None       # (hand x, hand y) in px when the fist closed
        grab_cursor = None       # cursor position when the fist closed
        click_latch = False      # one pinch = one click, until fingers separate again
        is_scrolling = False
        scroll_anchor_y = None
        # 2026-07-10 accuracy rewrite: single-frame pose flips caused ghost
        # grabs/releases -- a pose now has to hold for N consecutive frames
        # (~100ms at 30fps) before it takes effect, both directions.
        fist_frames = 0
        open_frames = 0
        pinch_frames = 0
        POSE_CONFIRM = 3
        seen_hand = False  # log the first detection once, so "tracking but no hand" is diagnosable

        fail_streak = 0
        try:
            while not self._stop_event.is_set():
                ok, frame = cap.read()
                if not ok:
                    # 2026-07-10: previously a silent infinite spin. Now the
                    # stall is logged and the camera is reopened -- read
                    # failures in a row mean the stream died, not one bad frame.
                    fail_streak += 1
                    if fail_streak == 100:
                        print("[gesture] Camera stopped delivering frames -- reopening it...")
                        cap.release()
                        new_cap = _open_camera("gesture_control")
                        if new_cap is None:
                            print("[gesture] Couldn't reopen the camera. Stopping gesture control -- say 'start gesture control' to retry.")
                            return
                        cap = new_cap
                        fail_streak = 0
                    else:
                        time.sleep(0.01)
                    continue
                fail_streak = 0
                frame = cv2.flip(frame, 1)
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                mp_image = mp_image_cls(image_format=mp_image_format.SRGB, data=rgb)

                frame_ms += 33  # VIDEO mode just needs monotonically increasing timestamps
                try:
                    result = detector.detect_for_video(mp_image, frame_ms)
                except RuntimeError as e:
                    # MediaPipe's dispatcher throws "cannot schedule new
                    # futures after shutdown" if a frame is in flight while
                    # the process/detector is tearing down (seen on real
                    # hardware 2026-07-10) -- exit the loop cleanly.
                    print(f"[gesture] Detector shut down ({e}) -- stopping gesture control.")
                    break

                if not result.hand_landmarks:
                    if is_grabbing:
                        pyautogui.mouseUp()
                        is_grabbing = False
                    is_scrolling = False
                    click_latch = False
                    continue

                if not seen_hand:
                    seen_hand = True
                    print("[gesture] Hand detected -- tracking is live.")

                landmarks = result.hand_landmarks[0]
                index_tip = landmarks[8]
                thumb_tip = landmarks[4]

                index_ext, middle_ext, ring_ext, pinky_ext = self._fingers_extended(landmarks)
                scroll_pose = index_ext and middle_ext and not ring_ext and not pinky_ext
                palm = landmarks[9]  # middle-finger knuckle: stablest point while the fist is closed
                hand_size = self._dist(landmarks[0], landmarks[9]) or 1e-6  # wrist->knuckle: scale reference

                # Pinch ratio is normalized by hand size, so it means the
                # same thing whether the hand is close to or far from the
                # camera (the old absolute threshold silently stopped
                # working past arm's length).
                pinch_ratio = self._dist(landmarks[8], landmarks[4]) / hand_size
                pinching = pinch_ratio < 0.40
                # A pinch curls the index finger, which can read as "not
                # extended" -- don't let an intentional pinch count as a fist.
                fist_pose = not (index_ext or middle_ext or ring_ext or pinky_ext) and not pinching

                # Debounced pose state (POSE_CONFIRM consecutive frames).
                fist_frames = fist_frames + 1 if fist_pose else 0
                open_frames = 0 if fist_pose else open_frames + 1

                # ── GRAB (closed fist): hold the mouse button and drag ──
                # Movement while grabbing is delta-based from where the fist
                # closed, so the cursor doesn't jump when the tracking anchor
                # switches from the (now curled) fingertip to the knuckle.
                if is_grabbing or fist_frames >= POSE_CONFIRM:
                    if not is_grabbing and fist_frames >= POSE_CONFIRM:
                        is_grabbing = True
                        grab_anchor = (palm.x * screen_w, palm.y * screen_h)
                        grab_cursor = (
                            smoothed_x if smoothed_x is not None else palm.x * screen_w,
                            smoothed_y if smoothed_y is not None else palm.y * screen_h,
                        )
                        pyautogui.mouseDown()
                    if is_grabbing and open_frames >= POSE_CONFIRM:
                        pyautogui.mouseUp()  # hand clearly opened -> release
                        is_grabbing = False
                    elif is_grabbing:
                        smoothed_x = grab_cursor[0] + (palm.x * screen_w - grab_anchor[0])
                        smoothed_y = grab_cursor[1] + (palm.y * screen_h - grab_anchor[1])
                        pyautogui.moveTo(int(smoothed_x), int(smoothed_y), duration=0)
                        is_scrolling = False
                        click_latch = False
                        pinch_frames = 0
                        continue

                # ── SCROLL (index+middle extended, ring+pinky curled) ──
                if scroll_pose:
                    hand_y_px = index_tip.y * screen_h
                    if not is_scrolling or scroll_anchor_y is None:
                        is_scrolling = True
                        scroll_anchor_y = hand_y_px
                    else:
                        delta = scroll_anchor_y - hand_y_px  # hand up -> scroll up
                        if abs(delta) > scroll_sensitivity:
                            pyautogui.scroll(int(delta / abs(delta)) * 3)
                            scroll_anchor_y = hand_y_px
                    continue
                else:
                    is_scrolling = False
                    scroll_anchor_y = None

                # ── POINT: cursor follows the index fingertip ──
                # Frozen while a pinch is forming: bringing thumb and index
                # together physically tugs the fingertip, which used to drag
                # the cursor off-target right before the click landed.
                if not pinching:
                    target_x = index_tip.x * screen_w
                    target_y = index_tip.y * screen_h
                    if smoothed_x is None:
                        smoothed_x, smoothed_y = target_x, target_y
                    else:
                        smoothed_x = smoothing * smoothed_x + (1 - smoothing) * target_x
                        smoothed_y = smoothing * smoothed_y + (1 - smoothing) * target_y
                    pyautogui.moveTo(int(smoothed_x), int(smoothed_y), duration=0)
                if smoothed_x is None:
                    continue  # no cursor position established yet

                # ── CLICK (thumb+index touch): one pinch = one click ──
                # Confirmed over POSE_CONFIRM-1 frames (rejects tracking
                # blips), latched with hysteresis (fingers must clearly
                # separate -- ratio > 0.55 -- before the next click), and
                # clicked at the pre-pinch cursor position, since the act of
                # pinching itself tugs the fingertip and would drag the
                # click off-target.
                if pinching:
                    pinch_frames += 1
                    if pinch_frames >= POSE_CONFIRM - 1 and not click_latch:
                        pyautogui.click(int(smoothed_x), int(smoothed_y))
                        click_latch = True
                else:
                    pinch_frames = 0
                    if pinch_ratio > 0.55:
                        click_latch = False
        finally:
            if is_grabbing:
                pyautogui.mouseUp()
            cap.release()


_service = _GestureService()


def start_gesture_control() -> str:
    """Turns on webcam hand-gesture control of the PC: pointing with the
    index finger moves the cursor, tapping thumb+index together is a mouse
    click, CLOSING THE FIST grabs and holds (moving the fist drags what was
    grabbed; opening the hand releases it), and extending index+middle
    fingers while moving the hand up/down scrolls. Call when the user asks
    for gesture control, hand control, or to grab/move things with their
    hand. The webcam turns on only while this is running.
    """
    return _service.start()


def stop_gesture_control() -> str:
    """Turns webcam hand-gesture control off (releases the webcam). Call
    when the user asks to stop/disable gesture or hand control.
    """
    return _service.stop()
