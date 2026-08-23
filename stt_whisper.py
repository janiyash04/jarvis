"""
Local Whisper speech-to-text -- 2026-07-21 (capability audit #4: "handle accents
instead of just pure American or British English").

The default STT is Google Web Speech (recognize_google) -- cloud, and weak on
non-US/UK accents. Whisper is markedly better across accents AND runs fully
offline. This wraps faster-whisper (CTranslate2, CPU int8 by default -- no GPU
required, no torch) as a drop-in transcriber for the audio SpeechRecognition
already captures.

Opt-in-safe: voice.listen_raw uses this only when config.STT_ENGINE selects it
AND faster-whisper is installed; otherwise it stays on the exact Google path as
before. Default STT_ENGINE is "auto" -> use Whisper if it's installed, else
Google. Model via config.STT_WHISPER_MODEL (default "small", multilingual, good
accent coverage; "base" is faster, "small.en" is English-only).

Install: `pip install faster-whisper` (first use downloads the model once).
"""

import tempfile

_model = None
_load_failed = False


def _get_model():
    global _model, _load_failed
    if _model is not None:
        return _model
    if _load_failed:
        return None
    try:
        import config
        from faster_whisper import WhisperModel
        name = getattr(config, "STT_WHISPER_MODEL", "small")
        _model = WhisperModel(name, device="cpu", compute_type="int8")
        return _model
    except Exception as exc:
        _load_failed = True
        print(f"[stt_whisper] Whisper unavailable ({exc}) -- staying on Google STT.")
        return None


def available() -> bool:
    """True if faster-whisper is importable (model loads lazily on first use)."""
    try:
        import faster_whisper  # noqa: F401
        return True
    except Exception:
        return False


def transcribe_wav_bytes(wav_bytes: bytes):
    """Transcribes WAV audio bytes locally. Returns lowercased text, or None on
    any failure so the caller can fall back to the cloud recognizer."""
    model = _get_model()
    if model is None or not wav_bytes:
        return None
    try:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            f.write(wav_bytes)
            path = f.name
        segments, _info = model.transcribe(path, beam_size=1, vad_filter=True)
        text = " ".join(seg.text for seg in segments).strip()
        import os
        try:
            os.unlink(path)
        except Exception:
            pass
        return text.lower() or None
    except Exception as exc:
        print(f"[stt_whisper] transcription failed ({exc}).")
        return None
