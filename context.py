"""
Lightweight, automatic situational context.

2026-07-10 built this so Jarvis had an ambient sense of "what time is it"
and a little standing background on the user, instead of only knowing
things when it happened to call a tool.

REVISED: relevance, provenance and a budget
-------------------------------------------
The original version appended ``memory.recent_facts(limit=5)`` to *every*
turn. Three problems came out of that:

1. **Recency is not relevance.** Asking about a database schema dragged in
   whatever was remembered most recently -- often an unrelated personal
   detail -- which pulls the model off-topic. This is the same class of
   complaint that got assignments removed from this line on 2026-07-15
   ("he keeps asking me about the assignment").
2. **Unbounded growth.** Facts, active project, watch text and lessons were
   concatenated with no token budget, on the latency-sensitive fast path.
3. **No provenance.** Recalled strings arrived unlabelled, so nothing could
   cite them, and text inside them was indistinguishable from instructions
   to the model.

Context is now retrieved *for the current prompt*, capped by a token budget,
labelled as untrusted data, and carries source ids. Retrieval degradation is
reported rather than silently downgraded to substring matching.

Still deliberately local-only and synchronous: Calendar/Gmail stay
tool-driven on request rather than auto-injected, to keep a network round
trip off every turn -- speed was the whole reason v1 was kept over v2/v3.
"""

import datetime

import memory

# Kept small on purpose: this rides along on every turn, so it should cost a
# handful of tokens, not compete with the conversation itself.
MEMORY_TOKEN_BUDGET = 220
MEMORY_TOP_K = 4


def _relevant_memory(prompt: str) -> tuple[str, dict]:
    """Query-scoped recall with citations, or ('', {}) if nothing fits."""
    if not prompt or not prompt.strip():
        return "", {}
    try:
        from agent.retrieval import retriever, wrap_untrusted

        result = retriever.retrieve(
            prompt,
            top_k=MEMORY_TOP_K,
            max_tokens=MEMORY_TOKEN_BUDGET,
        )
        if result.is_empty:
            return "", result.as_dict()
        return wrap_untrusted(result.items), result.as_dict()
    except Exception:
        # Context assembly must never break a turn.
        return "", {}


def snapshot(prompt: str = "") -> str:
    """A short context block to prepend to the user's message."""
    now = datetime.datetime.now().strftime("%A, %B %d %Y, %I:%M %p")

    # 2026-07-15: assignments are tool-only -- mentioned when asked, never
    # volunteered.
    due_part = ""

    memory_block, _trace = _relevant_memory(prompt)

    try:
        active_project = memory.active_project_context()
    except Exception:
        active_project = ""
    project_part = f" Active project: {active_project}." if active_project else ""

    # 2026-07-15: Watch Mode's ambient one-liner (only while the user has
    # opted in; '' otherwise).
    try:
        import watch_mode

        watching = watch_mode.current_context()
    except Exception:
        watching = ""
    watch_part = f" {watching}." if watching else ""

    # 2026-07-21: relevant lessons from past episodes (mind.py's learning
    # loop), so JARVIS applies what it and the user's corrections taught it.
    try:
        import mind

        lessons_part = mind.lessons_context(prompt) if prompt else ""
    except Exception:
        lessons_part = ""

    # 2026-10-08: self-monitoring note if the previous turn went badly.
    try:
        import metacog

        self_part = metacog.context_note()
    except Exception:
        self_part = ""

    header = (
        f"[context: it is currently {now}."
        f"{due_part}{project_part}{watch_part}{lessons_part}{self_part}]"
    )
    if memory_block:
        return f"{header}\n{memory_block}"
    return header


def snapshot_with_trace(prompt: str = "") -> tuple[str, dict]:
    """As ``snapshot``, plus the retrieval trace (mode, citations, degradation).

    Lets a turn record *why* it recalled what it recalled, and whether
    semantic search was actually available at the time -- previously
    invisible, because the fallback to substring matching was silent.
    """
    _block, trace = _relevant_memory(prompt)
    return snapshot(prompt), trace
