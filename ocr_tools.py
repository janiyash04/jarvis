"""
Local screen OCR -- 2026-07-21 (capability audit #2c: "a local OCR as a fast
track ... integrated directly into the screen worker").

Two jobs, both fully local and on-demand (a screenshot is taken only when one of
these is called -- same privacy stance as vision_tools/camera):

1. read_screen_text() -- pull the visible on-screen TEXT so JARVIS can read a
   page/dialog/error WITHOUT spending a Gemini vision call. Cheaper and faster
   than round-tripping a screenshot to the cloud for plain text.

2. find_text_on_screen("Save") -- locate a label and return its SCREEN
   COORDINATES. THIS is the upgrade the muscle executor (ui_task_runner) was
   waiting for: instead of needing Gemini to eyeball pixel coordinates, the loop
   can find "the Save button" itself and click it. Coordinates are real screen
   pixels (ImageGrab space == the same space desktop_control clicks in), so the
   result feeds straight into a run_ui_steps click.

Engine: prefers rapidocr-onnxruntime (ONNX, no torch/no system binary) and falls
back to pytesseract (needs the Tesseract binary installed). If neither is
available it says so plainly -- OCR simply isn't offered, nothing breaks.
Install one: `pip install rapidocr-onnxruntime`  (recommended, self-contained).
"""

import io

_engine = None          # cached loaded engine
_engine_kind = None     # "rapidocr" | "tesseract" | None
_probed = False


def _load_engine():
    global _engine, _engine_kind, _probed
    if _probed:
        return _engine
    _probed = True
    try:
        from rapidocr_onnxruntime import RapidOCR
        _engine = RapidOCR()
        _engine_kind = "rapidocr"
        return _engine
    except Exception:
        pass
    try:
        import pytesseract  # noqa: F401
        _engine = "pytesseract"
        _engine_kind = "tesseract"
        return _engine
    except Exception:
        _engine = None
        _engine_kind = None
        return None


# 2026-07-21: full-screen OCR at native resolution was ~30s. Downscaling the
# screenshot before inference is the big speed lever; we track the scale factor
# and divide detected coordinates back up, so click targets still land on the
# real pixel. Text stays legible to the detector well below native res.
_MAX_OCR_WIDTH = 1600


def _grab():
    """Returns (image, scale) -- scale is downscaled_width / real_width, so
    real_coord = detected_coord / scale."""
    from PIL import ImageGrab
    img = ImageGrab.grab()
    w, h = img.size
    if w > _MAX_OCR_WIDTH:
        scale = _MAX_OCR_WIDTH / w
        img = img.resize((_MAX_OCR_WIDTH, int(h * scale)))
        return img, scale
    return img, 1.0


def _detections(img, scale: float = 1.0):
    """Returns [(text, cx, cy)] -- text and the CENTER of its box in REAL
    screen pixels (coords divided back up by `scale`). Empty on any failure."""
    engine = _load_engine()
    if engine is None:
        return []
    inv = 1.0 / scale if scale else 1.0
    try:
        if _engine_kind == "rapidocr":
            import numpy as np
            # use_cls=False skips angle classification -- faster, fine for
            # upright screen text.
            result, _ = engine(np.array(img), use_cls=False)
            out = []
            for box, text, _score in (result or []):
                xs = [p[0] for p in box]
                ys = [p[1] for p in box]
                cx = int(sum(xs) / len(xs) * inv)
                cy = int(sum(ys) / len(ys) * inv)
                out.append((text, cx, cy))
            return out
        else:  # tesseract
            import pytesseract
            data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
            out = []
            for i, text in enumerate(data["text"]):
                if text and text.strip():
                    cx = int((data["left"][i] + data["width"][i] / 2) * inv)
                    cy = int((data["top"][i] + data["height"][i] / 2) * inv)
                    out.append((text, cx, cy))
            return out
    except Exception:
        return []


def warm_up() -> None:
    """Loads the OCR engine (and runs a tiny inference) so the FIRST real
    find_text/read isn't paying cold-start latency. Safe to call on a
    background thread at startup; a no-op if OCR isn't installed."""
    try:
        engine = _load_engine()
        if engine is None:
            return
        from PIL import Image
        import numpy as np
        blank = np.array(Image.new("RGB", (32, 32), "white"))
        if _engine_kind == "rapidocr":
            engine(blank, use_cls=False)
    except Exception:
        pass


def read_screen_text() -> str:
    """Reads the visible on-screen text using local OCR (no cloud call) and
    returns it. Use for reading a page, dialog, or error on screen when you
    just need the TEXT, cheaper than a full screen-vision call.
    """
    if _load_engine() is None:
        return ("Local OCR isn't installed, so I can't read the screen text "
                "locally. `pip install rapidocr-onnxruntime` enables it. "
                "(I can still use look_at_screen, which uses the cloud vision model.)")
    try:
        img, scale = _grab()
        dets = _detections(img, scale)
    except Exception as exc:
        return f"I couldn't OCR the screen: {exc}"
    if not dets:
        return "I ran local OCR but didn't find readable text on screen."
    return " ".join(t for t, _x, _y in dets)


def find_text_on_screen(text: str) -> str:
    """Finds on-screen text with local OCR and returns its screen coordinates,
    so you can then click it precisely with run_ui_steps / mouse_click. Use this
    to locate a button/label/field ("the Save button", "the search box") instead
    of guessing pixel coordinates.

    Args:
        text: The visible text to locate, e.g. "Save" or "Sign in".
    """
    if _load_engine() is None:
        return ("Local OCR isn't installed. `pip install rapidocr-onnxruntime` "
                "enables text-to-coordinate targeting.")
    needle = (text or "").strip().lower()
    if not needle:
        return "Tell me which on-screen text to find."
    try:
        img, scale = _grab()
        dets = _detections(img, scale)
    except Exception as exc:
        return f"I couldn't OCR the screen: {exc}"
    # exact-ish first, then substring
    exact = [(t, x, y) for t, x, y in dets if t.strip().lower() == needle]
    partial = [(t, x, y) for t, x, y in dets if needle in t.strip().lower()]
    hit = (exact or partial)
    if not hit:
        return f"I couldn't find '{text}' on screen."
    t, x, y = hit[0]
    return f"Found '{t}' at {x}, {y}. You can click there with run_ui_steps or mouse_click."
