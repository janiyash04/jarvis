"""
Lightweight, automatic situational context -- 2026-07-10 "make it
intelligent" pass, step 1 of several.

Previously Jarvis only knew whatever was in the current message plus
whatever it explicitly chose to call a tool for -- no ambient sense of
"what day/time is it" or "what's due soon" unless asked directly. This
builds one cheap, fully local snapshot (current time + assignments) that
gemini_client.py quietly prepends to every message, so replies are
grounded in real context without an extra tool round-trip.

Deliberately local-only, synchronous, no network calls: Calendar/Gmail
stay tool-driven on request rather than auto-injected here, specifically
to avoid adding a network round trip (OAuth-backed API call) to the
latency of every single turn -- the whole reason v1 was resurrected over
v2/v3 was speed, so this shouldn't cost any of that back.
"""

import datetime

import memory


def snapshot(prompt: str = "") -> str:
    """A short bracketed context line to prepend to the user's message.
    Kept intentionally brief -- this rides along on every turn, so it
    should cost a handful of tokens, not compete with the conversation.
    `prompt` (the user's message) lets it pull in past LESSONS relevant to
    this turn (mind.py's learning loop)."""
    now = datetime.datetime.now().strftime("%A, %B %d %Y, %I:%M %p")

    # 2026-07-15 ("get rid of the thing where he keeps asking me about the
    # assignment"): assignments used to ride along on EVERY message, so the
    # model constantly steered replies back to them no matter what the
    # conversation was about. They're now tool-only (get_assignments /
    # the daily briefing) -- mentioned when asked, never volunteered.
    due_part = ""

    # 2026-07-10: a handful of recently remembered facts, automatically --
    # previously Jarvis only used memory when it thought to call
    # recall_facts itself, which meant vague requests didn't actually get
    # filled in by what it already knew about the user unless it happened
    # to ask. A standing background of a few facts fixes that for free.
    try:
        facts = memory.recent_facts(limit=5)
    except Exception:
        facts = []
    facts_part = f" Known about the user: {'; '.join(facts)}." if facts else ""

    try:
        active_project = memory.active_project_context()
    except Exception:
        active_project = ""
    project_part = f" Active project: {active_project}." if active_project else ""

    # 2026-07-15: Watch Mode's ambient one-liner (only while the user has
    # opted in; '' otherwise) -- lets vague requests like "help me with
    # this" resolve against what's actually on screen.
    try:
        import watch_mode

        watching = watch_mode.current_context()
    except Exception:
        watching = ""
    watch_part = f" {watching}." if watching else ""

    # 2026-07-21: relevant lessons from past episodes (mind.py's learning loop)
    # -- so JARVIS applies what it (and the user's corrections) taught it, not
    # just remembered facts. Prompt-scoped so it's actually relevant, not noise.
    try:
        import mind
        lessons_part = mind.lessons_context(prompt) if prompt else ""
    except Exception:
        lessons_part = ""

    return f"[context: it is currently {now}.{due_part}{facts_part}{project_part}{watch_part}{lessons_part}]"
