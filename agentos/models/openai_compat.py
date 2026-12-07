"""OpenAI-compatible chat API adapter: Ollama (local, free), Groq, OpenRouter, LM Studio, OpenAI."""
from __future__ import annotations

import json
import os
import uuid
from typing import Any

import httpx

from .base import ModelError, ModelResponse, ToolCall

PRESETS = {
    "ollama": ("http://localhost:11434/v1", None),
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY"),
}


class OpenAICompatModel:
    def __init__(self, provider: str, model: str, base_url: str | None = None, api_key: str | None = None,
                 temperature: float = 0.3, timeout: float = 120, headers: dict[str, str] | None = None):
        default_url, key_env = PRESETS.get(provider, (None, None))
        self.base_url = (base_url or os.environ.get(f"{provider.upper()}_BASE_URL") or default_url or "").rstrip("/")
        if not self.base_url:
            raise ModelError(f"No base URL for provider '{provider}'; set {provider.upper()}_BASE_URL", retryable=False)
        self.api_key = api_key or (os.environ.get(key_env) if key_env else None) or "none"
        self.name = f"{provider}/{model}"
        self.model = model
        self.temperature = temperature
        self.timeout = timeout
        self.headers = dict(headers or {})

    @staticmethod
    def _messages(system: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "assistant":
                msg: dict[str, Any] = {"role": "assistant", "content": m.get("content") or None}
                if m.get("tool_calls"):
                    msg["tool_calls"] = [
                        {"id": tc["id"], "type": "function",
                         "function": {"name": tc["name"], "arguments": json.dumps(tc.get("args") or {})}}
                        for tc in m["tool_calls"]
                    ]
                out.append(msg)
            elif m["role"] == "tool":
                out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m.get("content", "")})
            else:
                out.append({"role": "user", "content": m.get("content", "")})
        return out

    async def complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelResponse:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": self._messages(system, messages),
            "temperature": self.temperature,
        }
        if tools:
            body["tools"] = [{"type": "function", "function": s} for s in tools]
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                r = await client.post(
                    f"{self.base_url}/chat/completions",
                    json=body,
                    headers={"Authorization": f"Bearer {self.api_key}", **self.headers},
                )
        except httpx.HTTPError as e:
            raise ModelError(f"{self.name} connection error: {e}", retryable=True) from e
        if r.status_code >= 400:
            raise ModelError(f"{self.name} HTTP {r.status_code}: {r.text[:500]}",
                             retryable=r.status_code in (408, 429) or r.status_code >= 500)
        data = r.json()
        msg = data["choices"][0]["message"]
        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function", {})
            raw = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw) if isinstance(raw, str) else raw
            except json.JSONDecodeError:
                args = {"_raw": raw}
            calls.append(ToolCall(id=tc.get("id") or uuid.uuid4().hex[:12], name=fn.get("name", ""), args=args or {}))
        u = data.get("usage") or {}
        return ModelResponse(
            text=msg.get("content") or "",
            tool_calls=calls,
            usage={"input": u.get("prompt_tokens", 0), "output": u.get("completion_tokens", 0)},
        )
