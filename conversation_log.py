"""
Persists the actual back-and-forth conversation to SQLite so Jarvis keeps
continuity across restarts -- 2026-07-10 "make it intelligent" pass, step 2.

Before this, remembered facts and taught procedures survived a restart
(memory.py) but the conversation itself didn't: the Gemini chat history
lived only in the one in-process `_chat` object in gemini_client.py, so
"what were we just talking about" was always answered with nothing the
moment the process restarted.

Every turn is logged here (raw user text and Jarvis's reply -- NOT the
[context: ...] line context.py prepends, since that's regenerated fresh
each call and would just look like stale/confusing noise if replayed
later). On startup, gemini_client.py seeds the new chat's history with the
most recent turns, so conversation continuity survives a restart without
needing a separate summarization step or extra API call.

Deliberately capped, not unbounded: replaying too much history back into
every new chat costs real tokens/latency on the very first message of each
run, which cuts against v1's whole reason for existing (speed). A recent
window is enough for "what were we just talking about"-style continuity.
"""

from memory_system.runtime import configure_session, finish_session, get_manager

MAX_TURNS_TO_REPLAY = 24  # ~12 exchanges -- enough for continuity, small enough to stay cheap
MAX_TURNS_TO_KEEP = 500  # prune beyond this so the table doesn't grow forever


def log_turn(role: str, text: str) -> None:
    """Records one turn (role is 'user' or 'model'). Silently does nothing
    on failure -- a logging hiccup should never break an actual reply."""
    if not text or not text.strip():
        return
    try:
        get_manager().log_turn(role, text)
    except Exception:
        pass


def recent_turns(limit: int = MAX_TURNS_TO_REPLAY) -> list[tuple[str, str]]:
    """Returns the most recent (role, text) turns, oldest first -- ready to
    seed a new chat's history."""
    turns = get_manager().recent_turns(limit)
    return [(turn.role, turn.text) for turn in turns]


def start_session(session_id: str) -> None:
    """Associates subsequent turns with a core runtime session ID."""
    try:
        configure_session(session_id)
    except Exception:
        pass


def end_session(session_id: str | None = None) -> None:
    """Closes a session and saves a bounded local summary when possible."""
    try:
        finish_session(session_id)
    except Exception:
        pass
