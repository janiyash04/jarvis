"""
On-demand camera HUD feed -- 2026-07-11 (blueprint Blocks 12 + 15, explicitly
requested: "show camera once i ask it to open camera not keep it always on,
and show my cursor moving with hand when asked").

Streams the webcam INTO the dashboard as a live tile (Block 12), with an
optional hand-tracking overlay + reticle and cursor control (Block 15 + the
hand-cursor ask). Frames are captured with OpenCV, optionally run through the
same MediaPipe hand landmarker gesture.py already uses (reused, not
re-written), drawn on, JPEG-encoded, and pushed to the page as data URLs via
the dashboard bridge (jarvis.setCameraFrame).

ON-DEMAND ONLY: nothing here runs until start() is called from a voice/typed
command, and stop() releases the webcam immediately. There is no background
capture and nothing is written to disk -- frames live in memory for the moment
they're on screen, exactly matching the privacy stance of vision_tools.py and
camera_tools.py.

Reuses gesture.py's hard-won real-hardware fixes (camera index auto-detect
with DirectShow, forced 640x480, the hand-landmark model download) rather than
duplicating them.

HONESTY NOTE: not run against a real webcam here. The per-frame push to the
WebView (base64 over the pywebview bridge) is the main performance unknown --
frames are downscaled and JPEG-compressed and the loop is capped at ~12 fps to
keep the bridge from choking; if it's laggy on your machine, lower _TARGET_FPS
or _STREAM_WIDTH. If MediaPipe/OpenCV aren't installed it degrades to a spoken
error, same as gesture.py.
"""

import base64
import threading
import time

import dashboard_bridge

_TARGET_FPS = 12          # cap the push rate so the WebView bridge keeps up
_STREAM_WIDTH = 480       # downscale width for the streamed frame (height scales to match)
_JPEG_QUALITY = 55


class _CameraFeed:
    def __init__(self):
        self._thread = None
        self._stop = threading.Event()
        self._show_hands = False
        self._control_cursor = False

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self, show_hands: bool = False, control_cursor: bool = False) -> str:
        try:
            import cv2  # noqa: F401
        except ImportError:
            return ("I can't open the camera -- the vision library isn't installed. "
                    "Run: pip install opencv-python (and mediapipe for hand tracking).")
        if control_cursor or show_hands:
            try:
                import mediapipe  # noqa: F401
                import pyautogui  # noqa: F401
            except ImportError as e:
                # Camera can still stream without the hand overlay.
                show_hands = False
                control_cursor = False
                print(f"[camera_feed] Hand tracking unavailable ({e}) -- showing the plain feed.")

        if self.running:
            # 2026-07-15 bug fix: the flags used to be assigned BEFORE this
            # check, so asking for hand-cursor control while the plain feed
            # was already streaming flipped the flags but the running thread
            # had never loaded the MediaPipe detector -- hand tracking
            # silently never activated. Same mode: nothing to do. Different
            # mode: restart the feed so the new mode actually takes effect.
            if (show_hands, control_cursor) == (self._show_hands, self._control_cursor):
                dashboard_bridge.open_camera()
                return "The camera's already up."
            self._stop.set()
            self._thread.join(timeout=5)

        self._show_hands = show_hands
        self._control_cursor = control_cursor

        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        if control_cursor:
            return ("Camera's up. Point with your index finger to move the cursor, "
                    "and pinch your thumb and finger together to click.")
        return "Camera's up on the dashboard."

    def stop(self) -> str:
        if not self.running:
            dashboard_bridge.close_camera()
            return "The camera wasn't on."
        self._stop.set()
        return "Camera off."

    # ── frame drawing ────────────────────────────────────────────────────

    @staticmethod
    def _draw_overlay(frame, landmarks, cv2):
        """Draws the hand skeleton + a reticle at the index fingertip onto the
        BGR frame (Block 15 HUD look)."""
        h, w = frame.shape[:2]
        pts = [(int(lm.x * w), int(lm.y * h)) for lm in landmarks]
        # simple connective skeleton (MediaPipe hand bone pairs)
        bones = [(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8),
                 (5, 9), (9, 10), (10, 11), (11, 12), (9, 13), (13, 14), (14, 15),
                 (15, 16), (13, 17), (17, 18), (18, 19), (19, 20), (0, 17)]
        for a, b in bones:
            cv2.line(frame, pts[a], pts[b], (255, 200, 90), 2)
        for (px, py) in pts:
            cv2.circle(frame, (px, py), 3, (230, 240, 255), -1)
        # reticle on the index fingertip (landmark 8)
        tx, ty = pts[8]
        cv2.circle(frame, (tx, ty), 16, (120, 255, 180), 2)
        cv2.line(frame, (tx - 22, ty), (tx + 22, ty), (120, 255, 180), 1)
        cv2.line(frame, (tx, ty - 22), (tx, ty + 22), (120, 255, 180), 1)

    @staticmethod
    def _apply_vignette(frame, cv2):
        """Darkens the frame edges so the tile blends into the dark dashboard
        (Block 15 borderless vignette)."""
        import numpy as np
        h, w = frame.shape[:2]
        kx = cv2.getGaussianKernel(w, w * 0.5)
        ky = cv2.getGaussianKernel(h, h * 0.5)
        mask = (ky @ kx.T)
        mask = mask / mask.max()
        mask = 0.35 + 0.65 * mask  # keep the centre bright, fade the edges
        return (frame * mask[:, :, None]).astype("uint8")

    # ── main loop ────────────────────────────────────────────────────────

    def _run(self):
        import cv2
        import gesture  # reuse its camera opener + model download

        detector = None
        mp_image_cls = mp_image_format = None
        pyautogui = None
        if self._show_hands or self._control_cursor:
            try:
                import mediapipe as mp
                from mediapipe.tasks import python as mp_python
                from mediapipe.tasks.python import vision as mp_vision
                model_path = gesture._ensure_model_downloaded()
                options = mp_vision.HandLandmarkerOptions(
                    base_options=mp_python.BaseOptions(model_asset_path=model_path),
                    running_mode=mp_vision.RunningMode.VIDEO,
                    num_hands=1,
                    min_hand_detection_confidence=0.6,
                    min_tracking_confidence=0.5,
                )
                detector = mp_vision.HandLandmarker.create_from_options(options)
                mp_image_cls, mp_image_format = mp.Image, mp.ImageFormat
            except Exception as e:
                print(f"[camera_feed] Couldn't start hand tracking ({e}) -- plain feed only.")
                detector = None
            if self._control_cursor:
                try:
                    import pyautogui as _pg
                    pyautogui = _pg
                    # 2026-07-15 bug fix: this used to set FAILSAFE = False --
                    # a MODULE-LEVEL global that silently disabled the
                    # mouse-to-corner emergency abort for ALL pyautogui users,
                    # including desktop_control.py's Gemini-driven mouse tools
                    # that deliberately rely on it as the last physical safety
                    # net. Keep it on; the moveTo/click calls below already
                    # catch FailSafeException, so hand tracking just can't
                    # push the cursor into the very corner (fine).
                    pyautogui.FAILSAFE = True
                except Exception:
                    pyautogui = None

        cap = gesture._open_camera("live_dashboard_feed")
        if cap is None:
            print("[camera_feed] No working webcam found. Set GESTURE_CAMERA_INDEX in .env if yours is elsewhere.")
            dashboard_bridge.close_camera()
            return

        dashboard_bridge.open_camera()

        screen_w = screen_h = None
        if pyautogui is not None:
            try:
                screen_w, screen_h = pyautogui.size()
            except Exception:
                pyautogui = None

        smoothed_x = smoothed_y = None
        click_latch = False
        frame_ms = 0
        interval = 1.0 / _TARGET_FPS

        try:
            while not self._stop.is_set():
                t0 = time.time()
                ok, frame = cap.read()
                if not ok:
                    time.sleep(0.02)
                    continue
                frame = cv2.flip(frame, 1)  # mirror -- feels natural

                if detector is not None:
                    try:
                        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                        mp_image = mp_image_cls(image_format=mp_image_format.SRGB, data=rgb)
                        frame_ms += 33
                        result = detector.detect_for_video(mp_image, frame_ms)
                    except Exception:
                        result = None
                    if result is not None and result.hand_landmarks:
                        landmarks = result.hand_landmarks[0]
                        self._draw_overlay(frame, landmarks, cv2)
                        if self._control_cursor and pyautogui is not None and screen_w:
                            smoothed_x, smoothed_y, click_latch = self._drive_cursor(
                                landmarks, screen_w, screen_h, smoothed_x, smoothed_y,
                                click_latch, pyautogui,
                            )

                try:
                    frame = self._apply_vignette(frame, cv2)
                except Exception:
                    pass

                # downscale + encode + push as a data URL
                h, w = frame.shape[:2]
                if w > _STREAM_WIDTH:
                    nh = int(h * _STREAM_WIDTH / w)
                    frame = cv2.resize(frame, (_STREAM_WIDTH, nh))
                ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, _JPEG_QUALITY])
                if ok:
                    data_url = "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")
                    dashboard_bridge.push_camera_frame(data_url)

                dt = time.time() - t0
                if dt < interval:
                    time.sleep(interval - dt)
        finally:
            try:
                cap.release()
            except Exception:
                pass
            dashboard_bridge.close_camera()

    @staticmethod
    def _dist(a, b):
        return ((a.x - b.x) ** 2 + (a.y - b.y) ** 2) ** 0.5

    def _drive_cursor(self, landmarks, screen_w, screen_h, sx, sy, click_latch, pyautogui):
        """Point to move (smoothed), pinch thumb+index to click. A trimmed-down
        version of gesture.py's pointer logic -- enough to 'see the cursor move
        with the hand' without the full grab/scroll gesture set."""
        index_tip = landmarks[8]
        hand_size = self._dist(landmarks[0], landmarks[9]) or 1e-6
        pinch_ratio = self._dist(landmarks[8], landmarks[4]) / hand_size
        pinching = pinch_ratio < 0.40

        if not pinching:
            tx, ty = index_tip.x * screen_w, index_tip.y * screen_h
            if sx is None:
                sx, sy = tx, ty
            else:
                sx = 0.5 * sx + 0.5 * tx
                sy = 0.5 * sy + 0.5 * ty
            try:
                pyautogui.moveTo(int(sx), int(sy), duration=0)
            except Exception:
                pass

        if pinching and not click_latch and sx is not None:
            try:
                pyautogui.click(int(sx), int(sy))
            except Exception:
                pass
            click_latch = True
        elif pinch_ratio > 0.55:
            click_latch = False
        return sx, sy, click_latch


_feed = _CameraFeed()


def open_camera() -> str:
    """Opens the webcam and shows the live camera feed as a tile on the
    dashboard. Call when the user asks to open/show the camera or see the
    webcam. The camera turns on only when this is called and stays on until
    close_camera -- never in the background.
    """
    return _feed.start(show_hands=False, control_cursor=False)


def control_cursor_with_hand() -> str:
    """Opens the camera feed WITH hand tracking and lets the user's hand move
    the mouse cursor: pointing with the index finger moves the cursor (shown
    live with a reticle over the hand), pinching thumb+index clicks. Call when
    the user asks to control the cursor/mouse with their hand, or to see their
    cursor move with their hand.
    """
    return _feed.start(show_hands=True, control_cursor=True)


def close_camera() -> str:
    """Turns the camera feed off and releases the webcam. Call when the user
    asks to close/stop/turn off the camera or hand control.
    """
    return _feed.stop()
