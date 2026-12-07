"""Google Gemini adapter (free tier works). Needs GEMINI_API_KEY or GOOGLE_API_KEY."""
from __future__ import annotations

import base64
import os
import uuid
from typing import Any

from .base import ModelError, ModelResponse, ToolCall


class GeminiModel:
    def __init__(self, model: str = "gemini-2.5-flash", api_key: str | None = None, temperature: float = 0.3,
                 client: object | None = None):
        """`client`: an existing google-genai Client to reuse (e.g. one built with a timeout)."""
        try:
            from google import genai
            from google.genai import types
        except ImportError as e:  # pragma: no cover
            raise ModelError("google-genai is not installed: pip install google-genai", retryable=False) from e
        key = api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not key and client is None:
            raise ModelError("Set GEMINI_API_KEY (free key: https://aistudio.google.com/apikey)", retryable=False)
        self.name = f"gemini/{model}"
        self.model = model
        self.temperature = temperature
        self._types = types
        self._client = client if client is not None else genai.Client(api_key=key)

    def _contents(self, messages: list[dict[str, Any]]) -> list[Any]:
        t = self._types
        contents: list[Any] = []
        for m in messages:
            role = m["role"]
            if role == "user":
                parts, grole = [t.Part(text=m.get("content") or " ")], "user"
            elif role == "assistant":
                parts = []
                if m.get("content"):
                    parts.append(t.Part(text=m["content"]))
                for tc in m.get("tool_calls") or []:
                    part = t.Part(function_call=t.FunctionCall(name=tc["name"], args=tc.get("args") or {}))
                    sig = (tc.get("meta") or {}).get("thought_signature")
                    if sig:
                        part.thought_signature = base64.b64decode(sig)
                    parts.append(part)
                if not parts:
                    parts = [t.Part(text=" ")]
                grole = "model"
            elif role == "tool":
                parts = [t.Part.from_function_response(name=m["name"], response={"result": m.get("content", "")})]
                grole = "user"
            else:
                continue
            # Gemini wants alternating turns: merge consecutive same-role turns.
            if contents and contents[-1].role == grole:
                contents[-1].parts.extend(parts)
            else:
                contents.append(t.Content(role=grole, parts=parts))
        return contents

    async def complete(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> ModelResponse:
        t = self._types
        decls = [
            t.FunctionDeclaration(name=s["name"], description=s["description"], parameters_json_schema=s["parameters"])
            for s in tools
        ]
        config = t.GenerateContentConfig(
            system_instruction=system,
            temperature=self.temperature,
            tools=[t.Tool(function_declarations=decls)] if decls else None,
            automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True),
        )
        try:
            resp = await self._client.aio.models.generate_content(
                model=self.model, contents=self._contents(messages), config=config
            )
        except Exception as e:
            msg = str(e)
            retryable = any(code in msg for code in ("429", "500", "502", "503", "504", "RESOURCE_EXHAUSTED", "UNAVAILABLE"))
            raise ModelError(f"Gemini error: {msg}", retryable=retryable) from e

        text_parts: list[str] = []
        calls: list[ToolCall] = []
        cand = (resp.candidates or [None])[0]
        for part in (cand.content.parts if cand and cand.content and cand.content.parts else []):
            if part.function_call:
                meta = {}
                if getattr(part, "thought_signature", None):
                    meta["thought_signature"] = base64.b64encode(part.thought_signature).decode()
                calls.append(
                    ToolCall(
                        id=part.function_call.id or uuid.uuid4().hex[:12],
                        name=part.function_call.name,
                        args=dict(part.function_call.args or {}),
                        meta=meta,
                    )
                )
            elif part.text and not getattr(part, "thought", False):
                text_parts.append(part.text)
        if not calls and not text_parts:
            reason = getattr(cand, "finish_reason", None) if cand else "no candidates"
            raise ModelError(f"Gemini returned an empty response (finish_reason={reason})", retryable=True)
        usage = {}
        if resp.usage_metadata:
            usage = {
                "input": resp.usage_metadata.prompt_token_count or 0,
                "output": resp.usage_metadata.candidates_token_count or 0,
            }
        return ModelResponse(text="".join(text_parts), tool_calls=calls, usage=usage)
