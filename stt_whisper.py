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


def _wav_to_float32_16k(wav_bytes: bytes):
    """Decode WAV bytes to the float32 16 kHz mono array faster-whisper takes.
    2026-11-01: passing a FILE made faster-whisper decode it with PyAV, and
    PyAV 19 dropped the 'metadata_errors' argument it passes -- every local
    transcription failed. Decoding here skips PyAV entirely."""
    import io
    import wave
    import numpy as np
    with wave.open(io.BytesIO(wav_bytes), "rb") as w:
        rate, channels, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError(f"unsupported sample width {width}")
    audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1)
    if rate != 16000 and audio.size:
        n = int(round(audio.size * 16000 / rate))
        audio = np.interp(np.linspace(0, audio.size - 1, n), np.arange(audio.size), audio).astype(np.float32)
    return audio


def transcribe_wav_bytes(wav_bytes: bytes):
    """Transcribes WAV audio bytes locally. Returns lowercased text, or None on
    any failure so the caller can fall back to the cloud recognizer."""
    model = _get_model()
    if model is None or not wav_bytes:
        return None
    try:
        audio = _wav_to_float32_16k(wav_bytes)
        segments, _info = model.transcribe(audio, beam_size=1, vad_filter=True)
        text = " ".join(seg.text for seg in segments).strip()
        return text.lower() or None
    except Exception as exc:
        print(f"[stt_whisper] transcription failed ({exc}).")
        return None
