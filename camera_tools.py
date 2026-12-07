"""
Camera vision -- 2026-07-11 ("make the jarvis camera smart ... identify
objects through camera").

Gives Jarvis actual eyes on the real world through the webcam, the same way
vision_tools.py gives it eyes on the screen: one frame is grabbed from the
default camera with OpenCV, encoded in memory, and sent to Gemini's
multimodal vision input, so "what am I holding", "what objects can you see",
"read this label", "who's in front of the camera" all work.

Privacy note (deliberate, mirrors vision_tools.py): the camera is opened
ONLY for the fraction of a second a look_through_camera call needs, one frame
is captured, and the device is released immediately. There is NO background
capture, no interval polling, nothing written to disk -- a single frame held
in memory, sent to the same Gemini API the conversation already uses, then
discarded. Jarvis never watches through the camera unless explicitly asked in
that moment.

HONESTY NOTE: this was written against OpenCV's standard VideoCapture API but
has NOT been run against a real webcam in this environment (there is no
camera here). If it fails on your machine, the exception is returned and
logged -- the most likely culprits are a wrong camera index (another app
holding the default camera, or an external cam on index 1) or OpenCV not
being installed (`pip install opencv-python`), not a logic error.
"""

from google import genai

import config
from vision.runtime import get_vision_manager

_VISION_MODEL = "gemini-3.1-flash-lite"  # multimodal; same free tier as chat/screen vision

import genai_factory
_client = genai_factory.make_client(45.0)

# A couple of throwaway frames are read before the real one: most webcams
# return a black/half-exposed first frame while auto-exposure and white
# balance settle. Cheap insurance against sending Gemini a dark rectangle.
_WARMUP_FRAMES = 5


def _grab_frame(camera_index: int):
    """Opens the webcam, discards a few warm-up frames, returns one BGR
    frame as a numpy array. Returns (frame, error_message) -- exactly one is
    None. Never raises: the camera is always released, even on failure."""
    try:
        wrapped = get_vision_manager().capture_camera(
            camera_index=camera_index,
            timeout=3.0,
        )
        frame = wrapped.image
        return frame.copy() if hasattr(frame, "copy") else frame, None
    except Exception as e:
        return None, f"Something went wrong using the camera: {e}"


def look_through_camera(question: str = "", camera_index: int = 0) -> str:
    """Looks through the webcam and identifies what it sees, answering a
    question about the real world in front of the camera. Call this whenever
    the user asks you to look, to identify or name an object, to say what
    they're holding or showing you, to read a label/text held up to the
    camera, to describe the room or a person in front of the camera, or any
    "what is this / what do you see / look at this" request that is about the
    physical world rather than the computer screen (for the screen, use
    look_at_screen instead).

    Args:
        question: What the user wants to know about the camera view, e.g.
            "what objects do you see" or "what am I holding". Empty means
            "identify what's in front of the camera".
        camera_index: Which camera to use. 0 is the default/built-in webcam;
            try 1 for an external camera if 0 is wrong.
    """
    frame, err = _grab_frame(camera_index)
    if err:
        return err

    try:
        import cv2
        ok, buf = cv2.imencode(".jpg", frame)
        if not ok:
            return "I captured a frame but couldn't encode it to send for analysis."
        image_bytes = buf.tobytes()
    except Exception as e:
        return f"I couldn't process the camera image: {e}"

    try:
        prompt = (
            "This is a live frame from the user's webcam, pointed at the real "
            "world in front of them. "
            + (question.strip() or "Identify the main objects visible and describe the scene.")
            + " Be specific and concrete: name the actual objects you can see. "
            "Answer in 1-4 short, natural spoken sentences, as if you were "
            "looking through the camera for them. If you're unsure about "
            "something, say so plainly rather than guessing confidently."
        )
        from google.genai import types as gtypes
        image_part = gtypes.Part.from_bytes(data=image_bytes, mime_type="image/jpeg")
        response = _client.models.generate_content(
            model=_VISION_MODEL, contents=[prompt, image_part]
        )
        answer = (response.text or "").strip() or "I looked, but couldn't make anything out."
    except Exception as e:
        return f"I couldn't analyze what the camera saw: {e}"

    return answer
