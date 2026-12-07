"""Jarvis's connection to Gemini.

HISTORY / WHY THIS CHANGED
--------------------------
This module used to hand Gemini a list of ~120 raw Python functions and let
the SDK's *automatic function calling* invoke them. The SDK would import the
callable and run it in-process the moment the model asked, which meant:

* no permission gate ran before a destructive action;
* no timeout bounded a hung tool;
* no postcondition was ever checked, so "the tool returned" and "the thing
  actually happened" were indistinguishable;
* nothing was recorded, so the final spoken sentence was whatever the model
  felt like saying -- including "Done, sir." for work that never occurred.

Tool execution now lives in the ``agent`` package: the model *proposes* a
call, the runtime validates, authorizes, executes with a timeout, verifies
the postcondition, records it in an execution ledger, and only then lets the
model speak -- and the truthfulness guard reconciles what it says against
that ledger before a word reaches the speakers.

What is preserved deliberately: the public ``ask()`` entry point (so
``providers/gemini`` and everything downstream is unchanged), the local
fast-path router, strong-model escalation with its quota back-off, and the
friendly error messages.
"""

import threading
import re
import time
from pathlib import Path

import config
import os
import context
import conversation_log
from prompts import PromptComposer

_prompt_composer = PromptComposer(Path(__file__).with_name("prompts"))
SYSTEM_INSTRUCTION = _prompt_composer.compose()

# 2026-10-08: model LADDERS instead of single models. Every Gemini model has
# its own free-tier quota, so when one is exhausted the next is tried before
# anything degrades (see config.py). STRONG_MODEL / FAST_MODEL keep their old
# meaning -- the first rung -- for everything that reads them.
FAST_MODEL = getattr(config, "GEMINI_FAST_MODEL", "gemini-3.5-flash-lite")
FAST_MODELS = tuple(dict.fromkeys(
    (FAST_MODEL,) + tuple(getattr(config, "GEMINI_FAST_FALLBACKS", ()))
))
STRONG_MODELS = tuple(getattr(config, "GEMINI_STRONG_MODELS", ())) or (config.GEMINI_STRONG_MODEL,)
STRONG_MODEL = STRONG_MODELS[0]  # only for questions that look like they need real reasoning

# 2026-07-10: a deliberately conservative heuristic for "this needs more than
# flash-lite" -- no extra API call to classify it (that would cost latency on
# every single turn, defeating the point). Biased toward false negatives
# (staying on the fast path) over false positives, since the fast path is the
# common case and should stay fast.
_HARD_KEYWORDS = (
    "why", "explain", "compare", "difference between", "pros and cons",
    "analyze", "debug", "figure out", "plan out", "walk me through",
    "which is better", "better than", "should i", "help me understand",
    "best way to", "reasoning", "think through",
    # creative asks benefit from the stronger model just as much as reasoning does
    "poem", "story about", "brainstorm", "come up with", "creative",
    "song about", "joke about", "write me a",
    # 2026-07-10: research/critical-thinking asks go strong too
    "research", "look into", "find out", "deep dive", "investigate",
    "prove", "disprove", "is it possible", "could it work", "feasible",
    "what do you think", "your opinion",
)


# 2026-10-09 (live log): "type 'check now' into the message box" ran on the
# fast flash-lite model, which chained low-level clicks, forgot window handles
# and ran out of steps. Anything that means operating the screen goes to the
# strong ladder, which plans better and hands off to computer.operate.
_SCREEN_TASK_KEYWORDS = (
    "on my screen", "on the screen", "click", "type ", "typing", "computer use",
    "mouse", "keyboard", "fill in", "fill out", "finish the", "complete the",
    "in chrome", "on the website", "on the page", "scroll", "drag",
)


_CODING_RE = re.compile(
    r"\b(build|write|create|make|code|develop|program|implement|refactor|debug|fix)\b[^.?!]{0,60}"
    r"\b(app|application|script|program|website|site|bot|extension|feature|function|class|api|game|"
    r"backend|frontend|server|codebase|repo|project|bug|code)\b")


# 2026-10-12 (eval): on "open Settings and tell me the Windows version" the
# chat model chained raw mouse.click/keyboard.press calls blind instead of
# handing the job to computer.operate, which watches the screen. On screen
# tasks those raw tools are hidden so the only way to act is the watched one.
_RAW_INPUT_TOOLS = frozenset({
    "mouse.move", "mouse.click", "mouse.drag", "mouse.scroll", "keyboard.type",
    "keyboard.press", "ui.run_steps", "cursor.hand_control",
})


def _is_screen_task(prompt: str) -> bool:
    text = (prompt or "").lower()
    return any(kw in text for kw in _SCREEN_TASK_KEYWORDS)


class _ScreenTaskClient:
    """Wraps any ModelClient and drops raw input tools from its tool list."""

    def __init__(self, inner):
        self._inner = inner

    def send(self, prompt, *, tool_results=(), tools=()):
        kept = [t for t in tools if str(t.get("name", "")) not in _RAW_INPUT_TOOLS]
        return self._inner.send(prompt, tool_results=tool_results, tools=kept)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _looks_hard(prompt: str) -> bool:
    text = prompt.lower()
    if len(prompt.split()) > 25:
        return True
    if any(kw in text for kw in _SCREEN_TASK_KEYWORDS):
        return True
    # 2026-10-12: heavy coding asks go to the strong ladder, which is
    # better at choosing coding.handoff (Claude) than writing it itself.
    if _CODING_RE.search(text):
        return True
    # 2026-10-11 (eval): flash-lite answered "4" to a 3 + 6 - 2 word problem.
    # Anything with two or more numbers plus a quantity question needs real
    # reasoning.
    if len(re.findall(r"\d+(?:\.\d+)?", text)) >= 2 and re.search(
            r"how (many|much|long|far)|total|left|remain|average|percent|per\b", text):
        return True
    return any(kw in text for kw in _HARD_KEYWORDS)


def _tool_catalog():
    """The tools the model may request, as declarative metadata.

    Note what this is *not*: a list of callables. Nothing here can be invoked
    by the SDK. See ``agent/catalog.py`` for the classification table and
    ``agent/gateway.py`` for the single execution path.
    """
    from agent import catalog

    return catalog.all_specs()


# Backwards-compatible shim: smoke_test_upgrades.py reports len(_TOOLS) as a
# rough capability count. It now reflects the catalogue.
_TOOLS = _tool_catalog()


def _seed_history() -> list:
    """Turns recent logged conversation turns into Content objects to seed
    a new chat with -- 2026-07-10: previously a restart wiped all
    conversation continuity, even though remembered facts/procedures
    survived it. Returns [] (a normal, empty history) on any failure --
    starting fresh beats crashing on startup."""
    try:
        from google.genai import types

        turns = conversation_log.recent_turns()
        return [
            types.Content(role=role, parts=[types.Part(text=text)])
            for role, text in turns
        ]
    except Exception as e:
        print(f"[gemini_client] Couldn't load conversation history, starting fresh: {e}")
        return []


def _is_transient(e: Exception) -> bool:
    """A brief "servers are overloaded" blip (503/UNAVAILABLE) is usually
    gone within a couple seconds -- worth one quiet retry before treating it
    as a real failure, unlike a quota/auth error which won't fix itself."""
    text = str(e).lower()
    return "503" in text or "unavailable" in text or "overloaded" in text


class ProviderTurnError(RuntimeError):
    """The model could not be reached for a turn. Carries the provider's
    own message so the existing 404/429/503 handling can classify it."""


_strong_model_disabled = False
_strong_disabled_until = 0.0  # 2026-07-15: quota-based escalation pause
# 2026-07-10: ask() can now be reached from two threads at once (the voice
# session loop AND the shell's typed-command handler). Serialize turns so two
# conversations don't interleave into one history.
_ask_lock = threading.Lock()
_cancel_event = threading.Event()


def cancel_active_requests() -> None:
    """Discard any provider response that completes after an emergency stop."""
    _cancel_event.set()
    try:
        from agent.gateway import gateway

        gateway.cancel()
    except Exception:
        pass
    # 2026-10-08: a computer-use run lives inside a tool call; cancelling the
    # turn must stop it too, or it keeps operating the screen unattended.
    try:
        import computer_use

        if computer_use.is_running():
            computer_use.stop_operating_computer()
    except Exception:
        pass


def _run_turn(prompt: str, model: str, *, source: str = "voice", client=None):
    """One full grounded turn against a given model.

    Returns the runtime's TurnResult so callers can inspect the ledger and
    the guard's decision, not just the text.

    2026-10-08: ``client`` lets a non-Gemini ModelClient (free_brain) run the
    exact same grounded turn -- same gateway, ledger and truthfulness guard.
    """
    from agent.model_client import GeminiModelClient
    from agent.runtime import handle_request

    annotated = f"{context.snapshot(prompt)}\n{prompt}"

    if client is None:
        # 2026-10-23 (eval): a 504 on 3.8 Flash cost 90 s x 2 tries before the
        # ladder moved on, so a word problem took 2 minutes. Strong models
        # have the rest of the ladder behind them: fail fast instead.
        client = GeminiModelClient(
            model=model,
            system_instruction=_prompt_composer.compose(prompt),
            history=_seed_history(),
            # 2026-11-01 (eval): a hung primary cost 60 s before failover
            # ("what's in front" took 67 s). Everyday turns finish in a few
            # seconds; 20 s means a stuck call fails over fast.
            timeout_seconds=40.0 if model in STRONG_MODELS else float(os.getenv("FAST_MODEL_TIMEOUT", "20")),
        )

    if _is_screen_task(prompt):
        client = _ScreenTaskClient(client)

    result = handle_request(
        annotated,
        client,
        source=source,
        cancel_event=_cancel_event,
        conversation_logger=None,  # logged below against the RAW prompt
        trace_sink=_log_trace,
    )

    # 2026-09-08 (log-verified regression): the tool loop converts a provider
    # exception into a provider_error RESULT rather than re-raising. That
    # silently orphaned every handler in this module that keys off the
    # exception -- the strong-model 429 fallback to the fast model, the
    # per-minute escalation pause, and _friendly_error's quota message. On
    # Aug 23 a 429 on gemini-3.5-flash fell back and answered; on Sep 8 the
    # identical 429 produced "I couldn't reach my language model just then"
    # twice in a row, with no fallback at all. Re-raise here so the seam
    # between the loop and this module carries failures the way it used to.
    # 2026-10-08 metacognition: review every finished turn (no model call).
    try:
        import metacog

        metacog.observe_turn(prompt, result)
    except Exception:
        pass

    if result.provider_failed:
        raise ProviderTurnError(result.provider_error or result.loop.stopped_because)
    return result


def _log_trace(trace) -> None:
    """Structured, privacy-safe turn trace.

    Deliberately logs decisions and tool names, never argument values or
    result content -- those can contain file paths, message bodies and
    clipboard text.
    """
    try:
        summary = (
            f"[agent] turn={trace.turn_id[:8]} src={trace.source} "
            f"transcript={trace.transcript_confidence} "
            f"iterations={trace.iterations} acted={trace.acted} "
            f"stopped={trace.stopped_because} guard_modified={trace.guard_modified}"
        )
        print(summary)
        for note in trace.guard_notes:
            print(f"[agent]   guard: {note}")
        for execution in trace.executions:
            print(
                f"[agent]   tool={execution['tool_name']} "
                f"state={execution['state']} "
                f"verified={execution['verification_passed']} "
                f"({execution['duration_ms']:.0f}ms)"
            )
    except Exception:
        pass


# 2026-10-08: per-model cooldowns for the ladders. model -> unix time it may
# be tried again. A 404 parks a model until restart; a per-day 429 until
# local midnight; a per-minute 429 for two minutes.
_model_cooldown: dict[str, float] = {}


def _is_quota_error(e: Exception) -> bool:
    text = str(e).lower()
    return "429" in text or "resource_exhausted" in text or "quota" in text


def _is_missing_model(e: Exception) -> bool:
    text = str(e).lower()
    return "404" in text or "not_found" in text or "not found" in text


def _is_busy(e: Exception) -> bool:
    text = str(e).lower()
    return any(m in text for m in ("503", "504", "500", "unavailable", "overloaded",
                                   "high demand", "deadline", "timed out", "timeout"))


def _is_connection_error(e: Exception) -> bool:
    text = f"{type(e).__name__} {e}".lower()
    return any(m in text for m in ("connection", "connecterror", "network", "ssl", "reset by peer",
                                   "name resolution", "remote end closed"))


def _note_model_failure(model: str, e: Exception) -> None:
    """Park a model that failed in a way that won't fix itself this turn."""
    text = str(e).lower()
    if _is_missing_model(e):
        _model_cooldown[model] = float("inf")
        print(f"[gemini_client] {model} doesn't exist for this API key -- skipping it until restart. Fix GEMINI_*_MODELS in .env.")
    elif _is_quota_error(e):
        import datetime as _dt
        if "perday" in text.replace("_", "").replace("-", "") or "per day" in text:
            now = _dt.datetime.now()
            midnight = (now + _dt.timedelta(days=1)).replace(hour=0, minute=0, second=5, microsecond=0)
            _model_cooldown[model] = time.time() + (midnight - now).total_seconds()
            print(f"[gemini_client] {model} daily quota exhausted -- skipping it until midnight.")
        else:
            _model_cooldown[model] = time.time() + 120
            print(f"[gemini_client] {model} rate-limited -- skipping it for two minutes.")


def _direct() -> bool:
    """True when turns go straight to the primary Gemini model (see config)."""
    return getattr(config, "BRAIN_ROUTING", "direct") != "smart"


def _ready(models) -> list:
    now = time.time()
    return [m for m in models if _model_cooldown.get(m, 0.0) <= now]


def _ask_free_chain(prompt: str):
    """2026-10-08: when every Gemini model is out of quota, try the free
    OpenAI-compatible providers (free_brain.py) -- WITH tools, through the
    same grounded turn. Returns the reply text, or None if none could help."""
    try:
        import free_brain
    except Exception as exc:
        print(f"[gemini_client] free_brain unavailable ({exc}).")
        return None
    for provider in free_brain.available():
        client = free_brain.OpenAICompatModelClient(
            provider,
            system_instruction=_prompt_composer.compose(prompt),
            history=free_brain.history(provider.history_turns),
        )
        try:
            result = _run_turn(prompt, provider.model, client=client)
        except Exception as exc:
            free_brain.mark_failure(provider.name, exc)
            continue
        print(f"[gemini_client] Answered with free provider {provider.name} ({provider.model}).")
        return result.text or "I'm not sure how to respond to that."
    return None


def _ask_fast(prompt: str) -> str:
    """The everyday path. Walks the fast ladder; if every fast model is out
    of quota, tries the free providers before giving up (the caller's
    _friendly_error then tries the local model)."""
    last_error = None
    for model in _ready(FAST_MODELS) or [FAST_MODEL]:
        try:
            try:
                result = _run_turn(prompt, model)
            except Exception as e:
                if not _is_transient(e):
                    raise
                print(f"[gemini_client] Transient error ({e}) -- retrying once after a short pause.")
                time.sleep(2)
                result = _run_turn(prompt, model)
            return result.text or "I'm not sure how to respond to that."
        except Exception as e:
            last_error = e
            if _cancel_event.is_set():
                raise
            if not (_is_quota_error(e) or _is_missing_model(e)):
                # Direct mode falls back only when the ENDPOINT failed
                # (5xx, timeout, connection) -- a 400 is a bad request that
                # another model would reject too.
                if not (_direct() and (_is_busy(e) or _is_connection_error(e))):
                    raise
                # Direct mode: the primary failed (timeout, 5xx, ...) --
                # this is exactly when fallback is allowed.
                print(f"[gemini_client] {model} failed ({type(e).__name__}) -- falling back.")
                continue
            _note_model_failure(model, e)
    if _direct() and STRONG_MODELS and not _cancel_event.is_set():
        for model in _ready(STRONG_MODELS):
            try:
                result = _run_turn(prompt, model)
                print(f"[gemini_client] Fallback answered with {model}.")
                return result.text or "I'm not sure how to respond to that."
            except Exception as e:
                last_error = e
                _note_model_failure(model, e)
    free = _ask_free_chain(prompt)
    if free is not None:
        return free
    raise last_error if last_error is not None else ProviderTurnError("no fast model available")


def _ask_strong(prompt: str) -> str:
    """One-off call to a stronger model for a question that looks like it
    needs real reasoning -- 2026-07-10. Falls back to the fast model on any
    failure so a problem with the stronger tier (quota, availability, etc.)
    never leaves Jarvis silent.

    2026-10-08: walks the free strong ladder (3.8 -> 3.7 -> 3.6 -> 3.5 Flash),
    then the free gpt-oss-120b class providers, and only THEN the fast model.
    """
    global _strong_model_disabled, _strong_disabled_until
    try:
        last_error = None
        for model in _ready(STRONG_MODELS):
            try:
                result = _run_turn(prompt, model)
                return result.text or "I'm not sure how to respond to that."
            except Exception as e:
                last_error = e
                _note_model_failure(model, e)
                if _is_busy(e):
                    # 2026-10-09 (live log 17:06): 3.8 Flash 503'd and the turn
                    # fell straight to flash-lite, skipping 3.7/3.6/3.5 Flash.
                    _model_cooldown[model] = time.time() + 180
                    print(f"[gemini_client] {model} is busy -- trying the next strong model.")
                    continue
                if not (_is_quota_error(e) or _is_missing_model(e)):
                    raise  # an unexpected failure: don't burn the whole ladder on it
        remaining = _ready(STRONG_MODELS)
        if not remaining:
            soonest = min((_model_cooldown.get(m, 0.0) for m in STRONG_MODELS), default=0.0)
            _strong_disabled_until = soonest
            _strong_model_disabled = soonest == float("inf")
        free = _ask_free_chain(prompt)
        if free is not None:
            return free
        raise last_error if last_error is not None else ProviderTurnError("every strong model is cooling down")
    except Exception as e:
        print(f"[gemini_client] Escalation failed ({e}) -- using the fast model for this turn instead.")
        return _ask_fast(prompt)


def ask(prompt: str) -> str:
    # Block 18 local tier: answer trivial intents (time/date/system status)
    # with no API call at all, saving a Gemini request for things that need it.
    import router
    local = router.try_local(prompt)
    if local is not None:
        print("[router] Answered locally (no API call).")
        conversation_log.log_turn("user", prompt)
        conversation_log.log_turn("model", local)
        return local

    # 2026-07-16 Tier 1: hand easy, provably tool-free turns to the local
    # Ollama model BEFORE spending a Gemini request. Skipped in direct mode.
    local_reply = None if _direct() else router.try_local_model(prompt, is_hard=_looks_hard(prompt))
    if local_reply is not None:
        print("[router] Answered with the local model (no Gemini request).")
        conversation_log.log_turn("user", prompt)
        conversation_log.log_turn("model", local_reply)
        return local_reply

    with _ask_lock:
        # 2026-07-15 bug fix: clearing only once we own the turn keeps a
        # pending cancel scoped to its request.
        _cancel_event.clear()
        try:
            from agent.gateway import gateway

            gateway.reset_cancel()
        except Exception:
            pass

        # 2026-10-11 local-first quick commands (escalate.py): the local model
        # gets first shot at short commands WITH safe tools; its answer is
        # kept only if the ledger proves the work happened, otherwise the
        # cloud takes over knowing what already ran.
        cloud_prompt = None
        if _direct():
            return _ask_locked(prompt)
        try:
            import escalate

            local_cmd = escalate.try_local_command(prompt, _run_turn)
            if local_cmd.text is not None and not _cancel_event.is_set():
                conversation_log.log_turn("user", prompt)
                conversation_log.log_turn("model", local_cmd.text)
                return local_cmd.text
            if local_cmd.note:
                cloud_prompt = f"{local_cmd.note}\n{prompt}"
        except Exception as e:
            print(f"[escalate] Local-first step skipped ({e}).")
        if _cancel_event.is_set():
            return "Cancelled."
        return _ask_locked(prompt, cloud_prompt=cloud_prompt)


def _ask_locked(prompt: str, *, cloud_prompt: str | None = None) -> str:
    try:
        escalate = not _direct() and _looks_hard(prompt) and bool(_ready(STRONG_MODELS))
        if escalate:
            print(f"[gemini_client] '{prompt}' looks like it needs real reasoning -- escalating to {_ready(STRONG_MODELS)[0]}.")
        turn_prompt = cloud_prompt or prompt
        reply = _ask_strong(turn_prompt) if escalate else _ask_fast(turn_prompt)
        if _cancel_event.is_set():
            return "Cancelled."

        # Log the RAW prompt (not the context-annotated version -- that line
        # is regenerated fresh every call and would just be stale noise if
        # replayed into a future session's seeded history).
        conversation_log.log_turn("user", prompt)
        conversation_log.log_turn("model", reply)

        return reply
    except Exception as e:
        return _friendly_error(e, prompt)


def _friendly_error(e: Exception, prompt: str = "") -> str:
    """Turns raw API exceptions into something short enough to actually say
    out loud, instead of reading a giant JSON error blob through the speakers."""
    message = str(e)
    lower = message.lower()

    if "resource_exhausted" in lower or "429" in message or "quota" in lower:
        # 2026-07-15: before apologizing, try the local Ollama model. It has
        # NO tools, so the reply is explicitly marked conversational-only --
        # see router.try_local_model. A text-only model must never be allowed
        # to imply it performed an action.
        try:
            import router
            from providers.ollama import generate_text

            if router.chat_model_ready():  # 404-safe: only if a chat model is pulled
                local_reply = generate_text(
                    "(Answer conversationally; you can't use tools right now.)\n" + prompt
                ) if prompt else None
                if local_reply:
                    print("[gemini_client] Gemini quota exhausted -- answered with the local model instead.")
                    return _guard_toolless_reply(local_reply)
        except Exception as exc:
            print(f"[gemini_client] Local fallback unavailable ({exc}).")
        return (
            "I've hit my Gemini API quota, so I can't think right now. "
            "Check your Google Cloud Console quota page, or just try again "
            "in a bit."
        )
    if "401" in message or "403" in message or "api_key_invalid" in lower or "permission" in lower:
        return "There's a problem with my API key — check the .env file."
    if "timeout" in lower or "deadline" in lower:
        return "That request timed out. Mind trying again?"

    print(f"[gemini_client] Full error: {message}")
    return f"I ran into an error talking to Gemini: {type(e).__name__}."


def _guard_toolless_reply(text: str) -> str:
    """Apply the truthfulness guard to a reply produced with no tools at all.

    An empty ledger means every completion claim is unsupported by
    construction, which is exactly right: a text-only local model cannot have
    opened, sent or deleted anything.
    """
    try:
        from agent.ledger import ExecutionLedger
        from agent.truthfulness import enforce

        return enforce(text, ExecutionLedger()).text
    except Exception:
        return text
