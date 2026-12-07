"""Free cloud brains beyond Gemini -- 2026-10-08.

WHY THIS EXISTS
---------------
JARVIS has exactly one cloud brain (Gemini's free tier). When its daily quota
runs out, the only fallback was the local Ollama model -- which has NO tools,
so for the rest of the day JARVIS could talk but not act.

Several providers hand out genuinely free, OpenAI-compatible API access to
large open models that support tool calling (gpt-oss-120b, Nemotron, Mistral).
This module turns any of them into a drop-in ``ModelClient`` for the existing
agent loop, so a fallback turn goes through the SAME gateway, permission
checks, verification, execution ledger and truthfulness guard as a Gemini
turn. Nothing about the safety model changes: the client only *reports* tool
calls; it never executes one.

ZERO COST BY CONSTRUCTION
-------------------------
Only providers with a free tier are listed, and a provider is used only if
its key is present in .env. No key -> it is skipped silently. None of these
require a card for the free tier (Mistral's free tier asks you to opt in to
data use; leave MISTRAL_API_KEY unset if you don't want that).

ORDER (override with FREE_LLM_CHAIN in .env)
--------------------------------------------
    cerebras    gpt-oss-120b, very fast, ~30k tokens/min
    nvidia      build.nvidia.com, high daily request allowance
    mistral     only if you set a key (see note above)
    openrouter  free ":free" models, but only ~50 requests/day
    groq        fast, but 8k tokens/min -- so it gets a trimmed tool list

Limits change often; when a provider 429s it is put on cooldown and the next
one is tried, so a stale number here costs a skipped request, not a failure.

PRIVACY NOTE: free tiers (Gemini's included) may log prompts. Everything sent
here is what Gemini would have received anyway; the privacy policy that keeps
restricted requests off the cloud runs before any of this.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
import json
import os
import re
import threading
import time

from agent.loop import ModelTurn, ToolCall, ToolOutcome


@dataclass(frozen=True)
class FreeProvider:
    name: str
    base_url: str
    key_env: str
    model: str
    # None = send the whole tool catalogue. A number = estimated token budget
    # for tool schemas; the most relevant tools that fit are sent instead.
    tool_token_budget: int | None = None
    # How many past conversation turns to replay (small-TPM providers get fewer).
    history_turns: int = 12
    extra_headers: tuple[tuple[str, str], ...] = ()

    @property
    def api_key(self) -> str:
        return os.getenv(self.key_env, "").strip()


PRESETS: dict[str, FreeProvider] = {
    "cerebras": FreeProvider(
        "cerebras", "https://api.cerebras.ai/v1", "CEREBRAS_API_KEY",
        "gpt-oss-120b",
    ),
    "nvidia": FreeProvider(
        "nvidia", "https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY",
        "moonshotai/kimi-k2.6",  # 2026-10-23: kimi-k3 and gpt-oss-120b were retired
    ),
    "mistral": FreeProvider(
        "mistral", "https://api.mistral.ai/v1", "MISTRAL_API_KEY",
        "mistral-medium-latest",
    ),
    "openrouter": FreeProvider(
        "openrouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY",
        "nvidia/nemotron-3-ultra-550b-a55b:free",  # largest free tool-capable model (checked 2026-10-09)
        extra_headers=(("X-Title", "JARVIS"),),
    ),
    "groq": FreeProvider(
        "groq", "https://api.groq.com/openai/v1", "GROQ_API_KEY",
        "openai/gpt-oss-120b", tool_token_budget=2200, history_turns=4,
    ),
}

DEFAULT_CHAIN = "cerebras,nvidia,mistral,openrouter,groq"

_cooldown_until: dict[str, float] = {}
_lock = threading.Lock()


class FreeProviderError(RuntimeError):
    """A free provider refused or failed a request. The message always
    starts with the HTTP status so gemini_client's 429/404 classifiers work."""


# -- configuration ---------------------------------------------------------

# 2026-11-23 (live log): NVIDIA retired moonshotai/kimi-k2.6 (410 Gone) and the
# provider went dark for a YEAR ("cooling down for 31536000s") until someone
# edited .env. Now a retired model triggers a lookup of the provider's model
# list and a switch to the best current one, remembered across restarts.
_REPLACEMENTS_FILE = __import__("pathlib").Path(__file__).with_name("jarvis_models.json")
_PREFERRED = ("kimi", "deepseek", "qwen3", "glm", "nemotron-ultra", "nemotron-super", "llama-3.3", "gpt-oss-120b",
              "mistral-large", "mistral-medium", "llama-4", "llama")
_NOT_CHAT = ("embed", "rerank", "reward", "guard", "safety", "vision", "-vl", "ocr", "whisper", "tts", "audio",
             "parse", "clip", "detector", "retriever", "nemoretriever", "coder-1", "base", "starcoder", "gliner",
             "pii", "ner", "translate", "riva", "asr", "cosmos", "flux", "stable", "sdxl", "nemoguard", "classif")
_CHATTY = ("instruct", "chat", "-it", "flash", "pro", "turbo", "large", "medium", "ultra", "super", "kimi", "glm",
           "deepseek", "qwen", "llama", "mistral", "minimax", "gpt-oss")


def _load_replacements() -> dict:
    try:
        return json.loads(_REPLACEMENTS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _ranked_candidates(model_ids: Sequence[str], retired: str) -> list[str]:
    """Chat models only, best first: preferred families (newest-looking first),
    then anything that still looks like a chat model."""
    candidates = [m for m in model_ids if m != retired and not any(bad in m.lower() for bad in _NOT_CHAT)]
    ranked: list[str] = []
    for key in _PREFERRED:
        for m in sorted((m for m in candidates if key in m.lower()), reverse=True):
            if m not in ranked:
                ranked.append(m)
    ranked += [m for m in candidates if m not in ranked and any(k in m.lower() for k in _CHATTY)]
    return ranked


def _pick_replacement(model_ids: Sequence[str], retired: str) -> str:
    ranked = _ranked_candidates(model_ids, retired)
    return ranked[0] if ranked else ""


def _answers(provider: "FreeProvider", model: str) -> bool:
    """2026-12-03: listed != usable. NVIDIA lists models this account can't call
    (404 'Function not found'), so a swap went kimi -> starcoder -> a PII tagger
    -> gemma-4b. Try a one-token request before trusting a replacement."""
    try:
        import requests
        r = requests.post(f"{provider.base_url}/chat/completions", timeout=30,
                          headers={"Authorization": f"Bearer {provider.api_key}"},
                          json={"model": model, "messages": [{"role": "user", "content": "Say OK"}], "max_tokens": 3})
        return r.status_code == 200 and bool((r.json().get("choices") or [{}])[0].get("message"))
    except Exception:
        return False


def _find_replacement(provider: "FreeProvider") -> None:
    try:
        import requests
        r = requests.get(f"{provider.base_url}/models", timeout=20,
                         headers={"Authorization": f"Bearer {provider.api_key}"})
        ids = [m.get("id", "") for m in (r.json().get("data") or []) if m.get("id")]
    except Exception as exc:
        print(f"[free_brain] couldn't list {provider.name} models ({str(exc)[:80]})")
        return
    data = _load_replacements()
    entry = data.setdefault(provider.name, {"dead": [], "to": ""})
    if provider.model not in entry["dead"]:
        entry["dead"].append(provider.model)
    alive = [m for m in ids if m not in entry["dead"]]
    new = ""
    for candidate in _ranked_candidates(alive, provider.model)[:8]:
        if _answers(provider, candidate):
            new = candidate
            break
        entry["dead"].append(candidate)
    if not new:
        print(f"[free_brain] {provider.name}: no working replacement for '{provider.model}' found.")
        try:
            _REPLACEMENTS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception:
            pass
        return
    entry["to"] = new
    try:
        _REPLACEMENTS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass
    with _lock:
        _cooldown_until.pop(provider.name, None)
    print(f"[free_brain] {provider.name}: '{provider.model}' is retired -- switched to '{new}'.")

def chain() -> list[FreeProvider]:
    """Providers in preference order, with per-provider model overrides
    (e.g. CEREBRAS_MODEL=qwen-3.8-27b) applied."""
    order = os.getenv("FREE_LLM_CHAIN", DEFAULT_CHAIN)
    providers = []
    for raw in order.split(","):
        name = raw.strip().lower()
        preset = PRESETS.get(name)
        if preset is None:
            continue
        model = os.getenv(f"{name.upper()}_MODEL", "").strip() or preset.model
        swap = _load_replacements().get(name) or {}
        if model in swap.get("dead", []) and swap.get("to"):
            model = swap["to"]
        providers.append(replace(preset, model=model))
    return providers


def configured() -> list[FreeProvider]:
    """Providers whose key is present, regardless of cooldown."""
    return [p for p in chain() if p.api_key]


def available(now: float | None = None) -> list[FreeProvider]:
    """Providers with a key that are not cooling down after a refusal."""
    now = time.time() if now is None else now
    with _lock:
        return [
            p for p in configured()
            if _cooldown_until.get(p.name, 0.0) <= now
        ]


def mark_failure(name: str, error: Exception | str, now: float | None = None) -> float:
    """Put a provider on cooldown according to how it failed. Returns the
    cooldown length in seconds (0 = no cooldown, e.g. a one-off blip)."""
    now = time.time() if now is None else now
    text = str(error).lower()
    if any(m in text for m in ("401", "403", "invalid api key", "unauthorized")):
        seconds = 365 * 24 * 3600.0  # bad key: off until restart / key fix
    elif ("404" in text or "410" in text or "model_not_found" in text or "does not exist" in text
          or "end of life" in text or "end of its life" in text):  # 2026-10-23: retired models answer 410 Gone
        seconds = 365 * 24 * 3600.0  # model id gone: off until a replacement is found
        provider = next((p for p in configured() if p.name == name), None)
        if provider is not None:
            threading.Thread(target=_find_replacement, args=(provider,), daemon=True).start()
    elif "429" in text or "rate limit" in text or "quota" in text or "402" in text:
        if "day" in text or "daily" in text or "402" in text:
            seconds = 3 * 3600.0
        else:
            seconds = 65.0
    elif any(m in text for m in ("500", "502", "503", "504", "timeout", "timed out")):
        seconds = 30.0
    else:
        seconds = 0.0
    if seconds:
        with _lock:
            _cooldown_until[name] = now + seconds
        print(f"[free_brain] {name} cooling down for {seconds:.0f}s ({str(error)[:120]})")
    return seconds


def reset_cooldowns() -> None:
    with _lock:
        _cooldown_until.clear()


def status() -> str:
    """One line per provider, for the self-check / a spoken status answer."""
    now = time.time()
    lines = []
    for p in chain():
        if not p.api_key:
            lines.append(f"{p.name}: no key ({p.key_env})")
            continue
        until = _cooldown_until.get(p.name, 0.0)
        if until > now:
            lines.append(f"{p.name}: cooling down {int(until - now)}s ({p.model})")
        else:
            lines.append(f"{p.name}: ready ({p.model})")
    return "\n".join(lines)


# -- tool schema helpers ---------------------------------------------------

_SAFE_NAME = re.compile(r"[^a-zA-Z0-9_-]")


def safe_tool_name(name: str) -> str:
    """OpenAI-style APIs only accept [a-zA-Z0-9_-]; the catalogue uses dots
    (``app.open``). ``__`` is reversible because no catalogue name uses it."""
    return _SAFE_NAME.sub("_", name.replace(".", "__"))[:64]


def _estimate_tokens(obj) -> int:
    return len(json.dumps(obj, default=str)) // 4 + 1


_WORD = re.compile(r"[a-z0-9]+")
_STOP = {
    "the", "a", "an", "to", "of", "and", "or", "for", "in", "on", "my", "me",
    "it", "is", "this", "that", "with", "can", "you", "please", "jarvis", "i",
}


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 1}


def select_tools(tools: Sequence[dict], prompt: str, budget: int | None) -> list[dict]:
    """Keep the tools most relevant to ``prompt`` that fit ``budget`` tokens.

    Relevance is plain word overlap between the request and each tool's
    name/description -- no extra model call, so it costs nothing. Memory
    recall tools are always kept: they are how the model looks things up.
    """
    tools = list(tools)
    if budget is None or _estimate_tokens(tools) <= budget:
        return tools
    want = _words(prompt)

    def score(tool: dict) -> float:
        name = str(tool.get("name", ""))
        haystack = _words(name.replace(".", " ").replace("_", " ") + " " + str(tool.get("description", "")))
        s = len(want & haystack)
        if any(k in name for k in ("recall", "search_memory", "remember")):
            s += 0.5
        return s

    ranked = sorted(tools, key=score, reverse=True)
    chosen, used = [], 0
    for tool in ranked:
        cost = _estimate_tokens(tool)
        if used + cost > budget:
            continue
        chosen.append(tool)
        used += cost
    return chosen


_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def _coerce_arguments(raw) -> dict:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except Exception:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


# -- the ModelClient -------------------------------------------------------

class OpenAICompatModelClient:
    """Stateless-per-turn client for any OpenAI-compatible endpoint.

    Mirrors ``agent.model_client.GeminiModelClient``: it reports tool calls,
    receives structured outcomes back, and never executes anything itself.
    """

    def __init__(
        self,
        provider: FreeProvider,
        *,
        system_instruction: str = "",
        history: Sequence[tuple[str, str]] = (),
        timeout_seconds: float = 60.0,
        post=None,
    ) -> None:
        self.provider = provider
        self._timeout = timeout_seconds
        self._post = post  # injectable for tests; defaults to requests.post
        self._messages: list[dict] = []
        if system_instruction:
            self._messages.append({"role": "system", "content": system_instruction})
        turns = list(history)[-provider.history_turns:] if provider.history_turns else []
        for role, text in turns:
            if not text:
                continue
            self._messages.append({
                "role": "assistant" if role in ("model", "assistant") else "user",
                "content": str(text),
            })
        self._started = False
        self._name_map: dict[str, str] = {}
        self._pending_call_ids: list[str] = []
        self._prompt = ""

    # -- ModelClient -----------------------------------------------------

    def send(
        self,
        prompt: str,
        *,
        tool_results: Sequence[ToolOutcome] = (),
        tools: Sequence[dict] = (),
    ) -> ModelTurn:
        if not self._started:
            self._prompt = prompt
            self._messages.append({"role": "user", "content": prompt})
            self._started = True
        elif tool_results or self._pending_call_ids:
            self._append_tool_results(tool_results)

        payload: dict[str, object] = {
            "model": self.provider.model,
            "messages": self._messages,
            "temperature": 0.6,
        }
        if tools:
            selected = select_tools(tools, self._prompt, self.provider.tool_token_budget)
            declarations = []
            for tool in selected:
                safe = safe_tool_name(str(tool["name"]))
                self._name_map[safe] = str(tool["name"])
                declarations.append({
                    "type": "function",
                    "function": {
                        "name": safe,
                        "description": str(tool.get("description", ""))[:1024],
                        "parameters": tool.get("parameters") or {"type": "object", "properties": {}},
                    },
                })
            if declarations:
                payload["tools"] = declarations
                payload["tool_choice"] = "auto"

        body = self._request(payload)
        return self._parse(body)

    # -- internals -------------------------------------------------------

    def _request(self, payload: dict) -> dict:
        post = self._post
        if post is None:
            import requests
            post = requests.post
        headers = {
            "Authorization": f"Bearer {self.provider.api_key}",
            "Content-Type": "application/json",
            "User-Agent": "jarvis/1.0",
        }
        headers.update(dict(self.provider.extra_headers))
        url = self.provider.base_url.rstrip("/") + "/chat/completions"
        try:
            response = post(url, headers=headers, json=payload, timeout=self._timeout)
        except Exception as exc:
            raise FreeProviderError(f"503 {self.provider.name} unreachable: {exc}") from exc
        code = getattr(response, "status_code", 0)
        if code >= 400:
            text = getattr(response, "text", "")[:400]
            raise FreeProviderError(f"{code} {self.provider.name}: {text}")
        try:
            return response.json()
        except Exception as exc:
            raise FreeProviderError(f"502 {self.provider.name} returned non-JSON: {exc}") from exc

    def _parse(self, body: dict) -> ModelTurn:
        choices = body.get("choices") or []
        if not choices:
            raise FreeProviderError(f"502 {self.provider.name} returned no choices")
        choice = choices[0] or {}
        message = choice.get("message") or {}
        text = _THINK.sub("", str(message.get("content") or "")).strip()

        calls: list[ToolCall] = []
        raw_calls = message.get("tool_calls") or []
        recorded_calls = []
        for index, raw in enumerate(raw_calls):
            function = (raw or {}).get("function") or {}
            safe = function.get("name")
            if not safe:
                continue
            call_id = raw.get("id") or f"call_{index}_{int(time.time() * 1000)}"
            calls.append(ToolCall(
                name=self._name_map.get(safe, safe.replace("__", ".")),
                arguments=_coerce_arguments(function.get("arguments")),
                call_id=call_id,
            ))
            recorded_calls.append({
                "id": call_id,
                "type": "function",
                "function": {"name": safe, "arguments": function.get("arguments") or "{}"},
            })

        assistant: dict[str, object] = {"role": "assistant", "content": text or None}
        if recorded_calls:
            assistant["tool_calls"] = recorded_calls
        if text or recorded_calls:
            self._messages.append(assistant)
        self._pending_call_ids = [c["id"] for c in recorded_calls]

        return ModelTurn(
            text=text,
            tool_calls=tuple(calls),
            finish_reason=str(choice.get("finish_reason")) if choice.get("finish_reason") else None,
        )

    def _append_tool_results(self, tool_results: Sequence[ToolOutcome]) -> None:
        by_id = {o.call.call_id: o for o in tool_results if o.call.call_id}
        unmatched = [o for o in tool_results if not o.call.call_id or o.call.call_id not in self._pending_call_ids]
        # Every tool_call id the model emitted MUST get a tool message back,
        # or OpenAI-style APIs reject the next request outright.
        for call_id in self._pending_call_ids:
            outcome = by_id.get(call_id)
            content = (
                json.dumps(outcome.as_model_payload(), default=str)
                if outcome is not None
                else json.dumps({"state": "not_executed", "verified": False})
            )
            self._messages.append({"role": "tool", "tool_call_id": call_id, "content": content})
        if unmatched:
            payload = json.dumps([o.as_model_payload() for o in unmatched], default=str)
            self._messages.append({"role": "user", "content": f"[tool results]\n{payload}"})
        self._pending_call_ids = []


def history(limit: int = 12) -> list[tuple[str, str]]:
    """Recent logged turns, oldest first; [] on any failure."""
    try:
        import conversation_log
        return list(conversation_log.recent_turns())[-limit:]
    except Exception:
        return []
