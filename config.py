import os
from dotenv import load_dotenv

load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

if not GEMINI_API_KEY:
    raise RuntimeError(
        "GEMINI_API_KEY not found. Copy .env.example to .env and paste in your "
        "free key from https://aistudio.google.com/apikey"
    )

# 2026-07-10: rate-limit numbers used by usage_tracker.py to answer "how many
# tasks can you still do". These are NOT fetched live from Google -- there is
# no API for remaining quota -- they're just your plan's actual limits, entered
# here. Defaults below are typical Gemini Flash-Lite free-tier numbers; check
# the Cloud Console quota page for your project's real numbers and override
# via .env (GEMINI_RPM_LIMIT / GEMINI_TPM_LIMIT / GEMINI_RPD_LIMIT) if different.
GEMINI_RPM_LIMIT = int(os.getenv("GEMINI_RPM_LIMIT", "15"))       # requests per minute
GEMINI_TPM_LIMIT = int(os.getenv("GEMINI_TPM_LIMIT", "250000"))   # tokens per minute
GEMINI_RPD_LIMIT = int(os.getenv("GEMINI_RPD_LIMIT", "1000"))     # requests per day

# 2026-07-10: model tier used only for questions that look like they need real
# reasoning (see gemini_client.py's _looks_hard) -- everything else stays on
# the fast/free flash-lite model.
# 2026-07-10 fix (log-verified): the previous default, "gemini-3.1-pro", does
# not exist on the API -- every escalated question 404'd (paying an extra
# failed round-trip in latency) and silently fell back to flash-lite, so the
# "strong model" feature had never actually worked. Per
# ai.google.dev/gemini-api/docs/models the current IDs are gemini-3.5-flash
# (stable), gemini-3.1-flash-lite (stable) and gemini-3.1-pro-preview
# (preview). gemini-3.5-flash is the stable choice. NOTE: check this model's
# quota/pricing on your Cloud Console quota page; override via .env
# (GEMINI_STRONG_MODEL) if your account's free tier treats it differently.
GEMINI_STRONG_MODEL = os.getenv("GEMINI_STRONG_MODEL", "gemini-3.5-flash")

# 2026-07-15: optional local model tier via Ollama (https://ollama.com).
# Entirely optional -- if Ollama isn't installed or running, JARVIS behaves
# exactly as before. When it IS running: (1) quota-exhausted Gemini turns
# fall back to the local model instead of an apology, and (2) requests the
# privacy policy blocks from the cloud have a local provider available.
# Install Ollama, then: `ollama pull llama3.2` (or set OLLAMA_MODEL in .env
# to any model you've pulled -- e.g. qwen3:8b for a stronger one).
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2")
# 2026-07-21: local embedding model for semantic long-term memory (audit #2d).
# Pull once: `ollama pull nomic-embed-text`. If absent, memory falls back to
# keyword search automatically.
OLLAMA_EMBED_MODEL = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")
# 2026-07-21 (audit #4): speech-to-text engine. "auto" = local Whisper if
# faster-whisper is installed (better accents, offline), else Google. "whisper"
# forces local; "google" keeps the cloud recognizer. Model via STT_WHISPER_MODEL.
STT_ENGINE = os.getenv("STT_ENGINE", "auto")
STT_WHISPER_MODEL = os.getenv("STT_WHISPER_MODEL", "small")

# 2026-07-17 (user preference: "I liked the previous voice better -- it just
# sounded robotic and hurt my ears"): the local JARVIS-timbre Piper voice is
# primary again -- instant, offline, and now paced, mood-colored, and
# ffmpeg-polished (see voice.py). "edge" (Microsoft neural en-GB, needs
# internet) remains the fallback, or set VOICE_PRIMARY=edge to flip.
VOICE_PRIMARY = os.getenv("VOICE_PRIMARY", "piper").strip().lower()

# 2026-07-15 proactivity: speak the daily briefing automatically on the
# first wake of each day. Set JARVIS_AUTO_BRIEFING=false to disable.
AUTO_BRIEFING = os.getenv("JARVIS_AUTO_BRIEFING", "true").strip().lower() != "false"
