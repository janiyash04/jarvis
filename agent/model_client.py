"""Adapter from the Gemini SDK to the runtime's ``ModelClient`` protocol.

Two things matter here.

**Automatic function calling is switched off.** The SDK will otherwise
resolve a model's function call by invoking the raw Python object itself,
which is the bypass this whole package exists to close. We ask for the tool
call, execute it ourselves through the gateway, and hand back a structured
result.

**Non-text parts are handled deliberately.** The project's logs contain
``there are non-text parts in the response: ['function_call',
'function_call'], returning concatenated text result from text parts`` --
the SDK's own warning that ``response.text`` silently drops tool calls. Read
through ``.text`` alone and a turn where the model asked for two tools looks
identical to a turn where it said nothing. We walk the candidate parts
explicitly instead.
"""

from __future__ import annotations

from collections.abc import Sequence
import json

from .loop import ModelTurn, ToolCall, ToolOutcome


def _coerce_arguments(raw: object) -> dict:
    if isinstance(raw, dict):
        return dict(raw)
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except Exception:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    if raw is None:
        return {}
    try:
        return dict(raw)  # SDK proto-map objects support this
    except Exception:
        return {}


def parse_response(response: object) -> ModelTurn:
    """Extract text and tool calls from a google-genai response.

    Written defensively: the SDK's response shape has changed across
    versions, and a missing attribute must degrade to "no tool calls"
    rather than raise inside the turn.
    """
    texts: list[str] = []
    calls: list[ToolCall] = []
    finish_reason = None

    candidates = getattr(response, "candidates", None) or []
    for candidate in candidates:
        if finish_reason is None:
            finish_reason = getattr(candidate, "finish_reason", None)
        content = getattr(candidate, "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            text = getattr(part, "text", None)
            if text:
                texts.append(text)
            function_call = getattr(part, "function_call", None)
            if function_call is not None:
                name = getattr(function_call, "name", None)
                if name:
                    calls.append(
                        ToolCall(
                            name=name,
                            arguments=_coerce_arguments(
                                getattr(function_call, "args", None)
                            ),
                            call_id=getattr(function_call, "id", None),
                        )
                    )

    if not texts and not calls:
        # Fall back to the convenience accessor for older SDK shapes.
        fallback = getattr(response, "text", None)
        if fallback:
            texts.append(fallback)

    return ModelTurn(
        text="".join(texts).strip(),
        tool_calls=tuple(calls),
        finish_reason=str(finish_reason) if finish_reason is not None else None,
    )


class GeminiModelClient:
    """Stateless-per-turn Gemini client that never executes tools itself."""

    def __init__(
        self,
        *,
        model: str,
        system_instruction: str = "",
        history: Sequence[object] = (),
        timeout_seconds: float | None = None,
    ) -> None:
        self._model = model
        self._system_instruction = system_instruction
        self._history = list(history)
        self._timeout_seconds = timeout_seconds
        self._contents: list[object] = list(history)
        self._started = False

    # -- ModelClient -----------------------------------------------------

    def send(
        self,
        prompt: str,
        *,
        tool_results: Sequence[ToolOutcome] = (),
        tools: Sequence[dict] = (),
    ) -> ModelTurn:
        from google.genai import types

        if not self._started:
            self._contents.append(
                types.Content(role="user", parts=[types.Part(text=prompt)])
            )
            self._started = True
        elif tool_results:
            # Report every tool outcome back as structured data. The state and
            # `verified` flag are included so the model cannot mistake "ran"
            # for "confirmed".
            payload = json.dumps(
                [outcome.as_model_payload() for outcome in tool_results],
                default=str,
            )
            self._contents.append(
                types.Content(
                    role="user",
                    parts=[types.Part(text=f"[tool results]\n{payload}")],
                )
            )

        config = self._build_config(tools, types)
        client = self._client()
        response = client.models.generate_content(
            model=self._model,
            contents=self._contents,
            config=config,
        )

        turn = parse_response(response)
        self._record_assistant_turn(turn, types)
        self._record_usage(response)
        return turn

    # -- internals -------------------------------------------------------

    def _client(self):
        import config as app_config
        from google import genai

        import genai_factory

        return genai_factory.make_client(self._timeout_seconds or 90.0)

    def _build_config(self, tools: Sequence[dict], types):
        kwargs: dict[str, object] = {}
        if self._system_instruction:
            kwargs["system_instruction"] = self._system_instruction

        if tools:
            declarations = [
                types.FunctionDeclaration(
                    name=tool["name"],
                    description=tool["description"],
                    parameters=tool["parameters"],
                )
                for tool in tools
            ]
            kwargs["tools"] = [types.Tool(function_declarations=declarations)]
            # The critical line: never let the SDK execute a tool for us.
            try:
                kwargs["automatic_function_calling"] = (
                    types.AutomaticFunctionCallingConfig(disable=True)
                )
            except Exception:
                # Older SDKs without the config object still honour passing
                # declarations rather than callables, which is the behaviour
                # we depend on.
                pass

        return types.GenerateContentConfig(**kwargs)

    def _record_assistant_turn(self, turn: ModelTurn, types) -> None:
        if turn.text:
            self._contents.append(
                types.Content(role="model", parts=[types.Part(text=turn.text)])
            )

    @staticmethod
    def _record_usage(response) -> None:
        try:
            from usage_tracker import record_usage

            record_usage(response)
        except Exception:
            pass
