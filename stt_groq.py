"""Cloud speech-to-text via Groq's free Whisper large-v3-turbo (2026-10-25).

Why: the local Whisper "small" model misheard short commands ("videocon",
"of course i love you song"). large-v3-turbo on Groq is far more accurate and
takes ~0.5s. Any failure -> returns None and voice.listen_raw() falls back to
local Whisper, then Google, exactly as before. A failure parks Groq STT for a
minute so a dead network doesn't add a timeout to every utterance.
"""
from __future__ import annotations

import os
import re
import time

_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
_MODEL = os.getenv("GROQ_STT_MODEL", "whisper-large-v3-turbo")
_TIMEOUT = float(os.getenv("GROQ_STT_TIMEOUT", "4"))
_parked_until = 0.0

# Vocabulary hint: Whisper spells names it was primed with correctly.
_PROMPT = ("Hey Jarvis. Yash. Open YouTube, Spotify, Chrome, Valorant, Discord, "
           "Telegram, Notepad, File Explorer. Play the song. Set a reminder. "
           "What's on my calendar? Check my Gmail.")

# Whisper invents these on silence/noise; treat them as nothing heard.
_HALLUCINATIONS = re.compile(
    r"^(thank you\.?|thanks for watching!?|you|bye\.?|\.+|subtitles by.*|"
    r"please subscribe.*|thank you for watching\.?)$", re.IGNORECASE)


def available() -> bool:
    return (bool(os.getenv("GROQ_API_KEY", "").strip())
            and os.getenv("STT_CLOUD", "on").lower() not in ("off", "0", "false")
            and time.time() >= _parked_until)


def transcribe_wav_bytes(wav_bytes: bytes, *, prompt: str | None = None, timeout: float | None = None,
                         park_on_error: bool = True) -> str | None:
    """Text (possibly '' for silence), or None if Groq couldn't be used.
    `prompt=""` turns off the vocabulary hint (it contains "Hey Jarvis", which
    would bias a wake-word double-check toward hearing it)."""
    global _parked_until
    if not available():
        return None
    try:
        import requests
        r = requests.post(
            _URL,
            headers={"Authorization": f"Bearer {os.getenv('GROQ_API_KEY', '').strip()}",
                     "User-Agent": "jarvis/1.0"},
            files={"file": ("speech.wav", wav_bytes, "audio/wav")},
            data={"model": _MODEL, "language": "en", "temperature": "0",
                  "prompt": _PROMPT if prompt is None else prompt, "response_format": "json"},
            timeout=_TIMEOUT if timeout is None else timeout,
        )
        if r.status_code != 200:
            if park_on_error:
                print(f"[voice] Groq STT {r.status_code} -- using local speech recognition for a minute.")
                _parked_until = time.time() + (600 if r.status_code in (401, 403) else 60)
            return None
        text = (r.json().get("text") or "").strip()
        if _HALLUCINATIONS.match(text) or text == _PROMPT:
            return ""
        return text.lower()
    except Exception as e:
        if park_on_error:
            print(f"[voice] Groq STT unavailable ({type(e).__name__}) -- using local speech recognition.")
            _parked_until = time.time() + 60
        return None
