"""Local model provider via Ollama -- 2026-07-15 (COMPARISON.md Phase A #1).

Runs text generation on the user's own machine through Ollama's HTTP API
(no new pip dependencies -- stdlib urllib only). Two jobs:

1. Registered in the provider registry AFTER Gemini, so the router can fall
   back to it when Gemini raises, and so LOCAL-only requests (privacy policy
   blocks cloud above PERSONAL classification) have a provider at all.
2. `generate_text()` is used directly by gemini_client as a graceful
   fallback when the Gemini quota is exhausted -- JARVIS keeps answering
   (without tools) instead of apologizing until midnight.

If Ollama isn't installed or isn't running, health() fails fast (1.5s) and
everything behaves exactly as before this module existed. Install:
https://ollama.com  then `ollama pull <model>` (see config.OLLAMA_MODEL).
"""

import json
import urllib.error
import urllib.request

from security.privacy import ProviderLocation

from ..models import (
    AICapability,
    AIRequest,
    AIResponse,
    ModelTier,
    ProviderCapabilities,
)

# Kept deliberately short: this is the no-tools conversational fallback, so
# it only needs persona and spoken-style rules, not the full prompt stack.
_SYSTEM = (
    "You are JARVIS, a personal voice assistant on the user's Windows PC. "
    "Your replies are spoken aloud: one to three short sentences, plain "
    "words, contractions, no markdown, no lists, no emoji. Understated, "
    "composed, occasionally dryly witty. Never start with 'It appears', "
    "'It seems', 'Certainly', or 'Of course'."
)


_resolved: dict[str, tuple[float, str]] = {}


def installed_chat_models(url: str, timeout: float = 1.5) -> list[str]:
    """Names of pulled models that can chat (embedding models excluded)."""
    try:
        with urllib.request.urlopen(f"{url}/api/tags", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
    except Exception:
        return []
    names = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
    return [n for n in names if "embed" not in n.lower()]


def _pick_model(url: str, wanted: str) -> str:
    """2026-10-08 (live log: '[ollama] Local generation failed (HTTP Error 404)'):
    OLLAMA_MODEL (default llama3.2) was never pulled, so every local fallback
    404'd. Use the configured model if it's installed, otherwise the first
    installed chat model. Cached for 5 minutes."""
    import time as _time

    cached = _resolved.get(wanted)
    if cached and _time.time() - cached[0] < 300:
        return cached[1]
    installed = installed_chat_models(url)
    base = wanted.split(":")[0]
    choice = next((n for n in installed if n == wanted or n.split(":")[0] == base), "")
    if not choice and installed:
        choice = installed[0]
        print(f"[ollama] '{wanted}' isn't pulled; using installed model '{choice}' instead.")
    _resolved[wanted] = (_time.time(), choice)
    return choice


def _settings() -> tuple[str, str]:
    import config

    url = getattr(config, "OLLAMA_URL", "http://localhost:11434").rstrip("/")
    wanted = getattr(config, "OLLAMA_MODEL", "llama3.2")
    return url, (_pick_model(url, wanted) or wanted)


def ollama_available(timeout: float = 1.5) -> tuple[bool, str]:
    """Fast reachability probe against the local Ollama server."""
    url, _ = _settings()
    try:
        with urllib.request.urlopen(f"{url}/api/tags", timeout=timeout) as resp:
            if resp.status == 200:
                return True, "ready"
            return False, f"http {resp.status}"
    except Exception as exc:
        return False, f"{type(exc).__name__}"


def generate_text(prompt: str, *, timeout: float = 60.0) -> str | None:
    """One local completion. Returns None (never raises) on any failure so
    callers can fall through to their existing behavior."""
    url, model = _settings()
    payload = json.dumps({
        "model": model,
        "prompt": prompt,
        "system": _SYSTEM,
        "stream": False,
        # 2026-10-09 (live log: "Memory's up at 94 percent"): qwen3:8b holds
        # ~5-6 GB while loaded, and Ollama keeps it for 5 min by default.
        # Unload after 1 min idle so the RAM comes back between uses.
        "keep_alive": "1m",
    }).encode("utf-8")
    request = urllib.request.Request(
        f"{url}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="ignore"))
        text = (body.get("response") or "").strip()
        return text or None
    except Exception as exc:
        print(f"[ollama] Local generation failed ({type(exc).__name__}: {exc}).")
        return None


class OllamaProvider:
    name = "ollama"
    capabilities = ProviderCapabilities(
        frozenset({AICapability.TEXT}),
        frozenset({ModelTier.FAST, ModelTier.STRONG}),
        ProviderLocation.LOCAL,
    )

    def generate(self, request: AIRequest) -> AIResponse:
        _, model = _settings()
        text = generate_text(request.prompt, timeout=request.timeout_seconds)
        if text is None:
            raise RuntimeError("Ollama generation failed")
        return AIResponse(text, self.name, model)

    def cancel(self) -> None:
        # Requests are bounded by their timeout; there is no persistent
        # session to cancel. Deliberately a no-op.
        return None

    def health(self) -> tuple[bool, str]:
        up, reason = ollama_available()
        if not up:
            return up, reason
        url, _ = _settings()
        # Up is not enough: with no chat model pulled every request 404s.
        if not installed_chat_models(url):
            return False, "no chat model pulled (run: ollama pull qwen3:8b)"
        return True, "ready"
