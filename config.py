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
GEMINI_STRONG_MODEL = os.getenv("GEMINI_STRONG_MODEL", "gemini-3.8-flash")

# 2026-10-08 ("make it the most intelligent without spending any money"):
# every Gemini model has its OWN free-tier quota, so instead of one strong
# model and one fast model, JARVIS now walks a LADDER of free models. When
# the best one 429s it drops to the next, which multiplies the free daily
# capacity instead of falling straight to flash-lite. Per
# ai.google.dev/gemini-api/docs/models (checked 2026-10-08): gemini-3.8-flash
# is the newest stable Flash, gemini-3.5-flash-lite the newest Flash-Lite.
# gemini-3.1-pro-preview is NOT on the free tier, so it is deliberately absent.
# Override any of these in .env as comma-separated lists.
def _model_list(env_name: str, default: str) -> tuple:
    raw = os.getenv(env_name, default)
    return tuple(dict.fromkeys(m.strip() for m in raw.split(",") if m.strip()))


GEMINI_STRONG_MODELS = _model_list(
    "GEMINI_STRONG_MODELS",
    f"{GEMINI_STRONG_MODEL},gemini-3.8-flash,gemini-3.7-flash,gemini-3.6-flash,gemini-3.5-flash",
)
GEMINI_FAST_MODEL = os.getenv("GEMINI_FAST_MODEL", "gemini-3.5-flash-lite")
# 2026-10-30 latency: "direct" (default) sends every turn straight to the
# primary Gemini model above. The Groq fast lane, the local Ollama tiers and
# the proactive escalation to stronger models are skipped; the fallbacks
# (other Gemini models, then the free providers) run ONLY when the primary
# call fails. "smart" restores the old multi-tier routing.
BRAIN_ROUTING = os.getenv("BRAIN_ROUTING", "direct").strip().lower()
GEMINI_FAST_FALLBACKS = _model_list("GEMINI_FAST_FALLBACKS", "gemini-3.1-flash-lite")

# 2026-10-08: computer use (computer_use.py) -- the vision models that drive
# the screen, tried in order. Defaults to the strong ladder. Screen watch
# (watch_mode.start_screen_watch) uses SCREEN_WATCH_MODEL and calls it at
# most once per SCREEN_WATCH_MIN_GAP seconds, only when the screen changed.
COMPUTER_USE_MODELS = _model_list("COMPUTER_USE_MODELS", ",".join(GEMINI_STRONG_MODELS))
SCREEN_WATCH_MODEL = os.getenv("SCREEN_WATCH_MODEL", GEMINI_FAST_MODEL)
SCREEN_WATCH_MIN_GAP = int(os.getenv("SCREEN_WATCH_MIN_GAP", "90"))

# 2026-10-08: free OpenAI-compatible providers used only after the whole
# Gemini ladder is out of quota (see free_brain.py). Each is used only if its
# key is set: CEREBRAS_API_KEY, NVIDIA_API_KEY, MISTRAL_API_KEY,
# OPENROUTER_API_KEY, GROQ_API_KEY. Order via FREE_LLM_CHAIN.
FREE_LLM_CHAIN = os.getenv("FREE_LLM_CHAIN", "cerebras,nvidia,mistral,openrouter,groq")

# 2026-10-08: Telegram channel (telegram_channel.py). Leave the token blank to
# keep it off. TELEGRAM_OWNER_ID is YOUR numeric chat id -- the bot ignores
# everyone else (it tells you your id the first time you message it).
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_OWNER_ID = os.getenv("TELEGRAM_OWNER_ID", "").strip()

# 2026-10-08: offline wake word (openWakeWord's pretrained "hey jarvis").
# "auto" = use it if the package is installed, else the old STT-polling loop.
# "openwakeword" forces it; "stt" keeps the old loop. Sensitivity 0..1:
# higher = fewer false wakes but needs a clearer "hey jarvis".
WAKE_ENGINE = os.getenv("WAKE_ENGINE", "auto").strip().lower()
WAKE_THRESHOLD = float(os.getenv("WAKE_THRESHOLD", "0.5"))

# 2026-07-15: optional local model tier via Ollama (https://ollama.com).
# Entirely optional -- if Ollama isn't installed or running, JARVIS behaves
# exactly as before. When it IS running: (1) quota-exhausted Gemini turns
# fall back to the local model instead of an apology, and (2) requests the
# privacy policy blocks from the cloud have a local provider available.
# Install Ollama, then: `ollama pull llama3.2` (or set OLLAMA_MODEL in .env
# to any model you've pulled -- e.g. qwen3:8b for a stronger one).
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2")  # stronger free option: qwen3:8b (needs ~6 GB RAM)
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
