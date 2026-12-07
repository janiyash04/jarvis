"""Model factory. Spec format: "<provider>/<model>", e.g.
  gemini/gemini-2.5-flash   ollama/llama3.1   groq/llama-3.3-70b-versatile   openrouter/<model>   echo
"""
from __future__ import annotations

from .base import Model, ModelError, ModelResponse, ToolCall
from .scripted import EchoModel, ScriptedModel


def make_model(spec: str) -> Model:
    if spec == "echo":
        return EchoModel()
    provider, _, model = spec.partition("/")
    if not model:
        raise ModelError(f"Model spec must look like 'provider/model', got '{spec}'", retryable=False)
    if provider == "gemini":
        from .gemini import GeminiModel
        return GeminiModel(model)
    from .openai_compat import OpenAICompatModel
    return OpenAICompatModel(provider, model)


__all__ = ["Model", "ModelError", "ModelResponse", "ToolCall", "ScriptedModel", "EchoModel", "make_model"]
