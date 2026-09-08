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
import time
from pathlib import Path

import config
import context
import conversation_log
from prompts import PromptComposer

_prompt_composer = PromptComposer(Path(__file__).with_name("prompts"))
SYSTEM_INSTRUCTION = _prompt_composer.compose()

FAST_MODEL = "gemini-3.1-flash-lite"  # default -- fast and free, used for nearly everything
STRONG_MODEL = config.GEMINI_STRONG_MODEL  # only for questions that look like they need real reasoning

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


def _looks_hard(prompt: str) -> bool:
    text = prompt.lower()
    if len(prompt.split()) > 25:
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


def _run_turn(prompt: str, model: str, *, source: str = "voice"):
    """One full grounded turn against a given model.

    Returns the runtime's TurnResult so callers can inspect the ledger and
    the guard's decision, not just the text.
    """
    from agent.model_client import GeminiModelClient
    from agent.runtime import handle_request

    annotated = f"{context.snapshot(prompt)}\n{prompt}"

    client = GeminiModelClient(
        model=model,
        system_instruction=_prompt_composer.compose(prompt),
        history=_seed_history(),
    )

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


def _ask_fast(prompt: str) -> str:
    try:
        result = _run_turn(prompt, FAST_MODEL)
    except Exception as e:
        if not _is_transient(e):
            raise
        print(f"[gemini_client] Transient error ({e}) -- retrying once after a short pause.")
        time.sleep(2)
        result = _run_turn(prompt, FAST_MODEL)
    return result.text or "I'm not sure how to respond to that."


def _ask_strong(prompt: str) -> str:
    """One-off call to a stronger model for a question that looks like it
    needs real reasoning -- 2026-07-10. Falls back to the fast model on any
    failure so a problem with the stronger tier (quota, availability, etc.)
    never leaves Jarvis silent."""
    global _strong_model_disabled, _strong_disabled_until
    try:
        result = _run_turn(prompt, STRONG_MODEL)
        return result.text or "I'm not sure how to respond to that."
    except Exception as e:
        # 2026-07-10 fix (log-verified): when the strong model is
        # misconfigured/unavailable (404 NOT_FOUND), every single "hard"
        # question was paying a doomed extra API round-trip before falling
        # back. A permanent-looking failure now disables escalation for the
        # rest of the process instead of retrying it forever.
        text = str(e).lower()
        if "404" in text or "not_found" in text or "not found" in text:
            _strong_model_disabled = True
            print(f"[gemini_client] {STRONG_MODEL} doesn't exist for this API key -- disabling escalation until restart. Set GEMINI_STRONG_MODEL in .env to a valid model.")
        elif "429" in text or "resource_exhausted" in text or "quota" in text:
            # 2026-07-15 bug fix: a per-DAY quota error disables escalation
            # until local midnight; a per-minute one backs off for two minutes.
            import datetime as _dt
            if "perday" in text.replace("_", "").replace("-", "") or "per day" in text:
                now = _dt.datetime.now()
                midnight = (now + _dt.timedelta(days=1)).replace(hour=0, minute=0, second=5, microsecond=0)
                _strong_disabled_until = time.time() + (midnight - now).total_seconds()
                print(f"[gemini_client] {STRONG_MODEL} daily quota exhausted -- escalation paused until midnight.")
            else:
                _strong_disabled_until = time.time() + 120
                print(f"[gemini_client] {STRONG_MODEL} rate-limited -- escalation paused for two minutes.")
        print(f"[gemini_client] Escalation to {STRONG_MODEL} failed ({e}) -- using the fast model for this turn instead.")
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
    # Ollama model BEFORE spending a Gemini request.
    local_reply = router.try_local_model(prompt, is_hard=_looks_hard(prompt))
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
        return _ask_locked(prompt)


def _ask_locked(prompt: str) -> str:
    try:
        escalate = (
            _looks_hard(prompt)
            and not _strong_model_disabled
            and time.time() >= _strong_disabled_until
        )
        if escalate:
            print(f"[gemini_client] '{prompt}' looks like it needs real reasoning -- escalating to {STRONG_MODEL}.")
        reply = _ask_strong(prompt) if escalate else _ask_fast(prompt)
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
