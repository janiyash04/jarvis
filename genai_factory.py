"""One place to build google-genai clients WITH a timeout -- 2026-10-08.

Found in the live log: a vision call started at 18:40:24 and never returned.
Every genai.Client in the project was built with no HTTP timeout, so one
stalled request froze the whole turn (and, inside a tool, held it for up to the
tool's 16-minute budget) with nothing in the log. A timed-out request now
raises, which the existing retry / model-ladder / friendly-error paths already
handle.
"""

from __future__ import annotations

DEFAULT_TIMEOUT_SECONDS = 60.0


_clients: dict = {}


def make_client(timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS):
    """2026-10-23 (latency profile): building a client loads the SSL
    certificate store, about 0.8 s, and this ran before EVERY model call.
    Clients are now reused per (key, timeout)."""
    import config

    key = (config.GEMINI_API_KEY, float(timeout_seconds))
    client = _clients.get(key)
    if client is None:
        client = _clients[key] = _build_client(timeout_seconds)
    return client


def _build_client(timeout_seconds: float):
    import config
    from google import genai

    try:
        from google.genai import types
        options = types.HttpOptions(timeout=int(timeout_seconds * 1000))  # milliseconds
        return genai.Client(api_key=config.GEMINI_API_KEY, http_options=options)
    except (TypeError, AttributeError):
        # Older SDKs without HttpOptions(timeout=...): better a client than none.
        return genai.Client(api_key=config.GEMINI_API_KEY)
