"""
Persistent memory for Jarvis -- 2026-07-10 addition, direct request: "teach
it some stuff". Before this, v1 had zero persistence (see PROJECT_STATE.md's
Appendix, §7: "No persistent memory... there is no database... of any
kind") -- everything Jarvis "knew" lived only in the current Gemini chat
session and vanished the moment it restarted.

Deliberately a simple SQLite facts table with substring search, not the
embedding-based semantic search v2/v3 built -- keeping v1's dependency
footprint and startup time minimal (no PyTorch/sentence-transformers) is
the whole reason v1 is fast, and one person's remembered facts is a small
enough list that substring matching (or just handing Gemini the whole
list) works fine in practice without needing a vector search stack.
"""

import sqlite3
from pathlib import Path
import voice

from memory_system.policy import MemoryPolicy
from memory_system.runtime import get_manager

_DB_PATH = Path(__file__).parent / "jarvis_memory.db"
_MEMORY_POLICY = MemoryPolicy()


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_DB_PATH)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS facts ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "fact TEXT NOT NULL, "
        "created_at TEXT DEFAULT CURRENT_TIMESTAMP)"
    )
    # 2026-07-10: procedures -- taught multi-step "how to do X" sequences,
    # e.g. "to open assignments: 1) open the Claude assignments folder,
    # 2) tell me what's due soon". Stored as plain-language steps, not a
    # literal recorded macro of raw tool calls -- Gemini itself is the
    # interpreter: recall_procedure() hands back the steps text, and Gemini
    # follows them using its existing tools (open_application, get_assignments,
    # etc.), the same way it would follow a live instruction from the user.
    # This needs no separate "macro executor" engine, and it means a taught
    # procedure automatically benefits from whatever tools exist (including
    # ones added later), not a frozen snapshot of tool calls.
    conn.execute(
        "CREATE TABLE IF NOT EXISTS procedures ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "name TEXT NOT NULL, "
        "steps TEXT NOT NULL, "
        "created_at TEXT DEFAULT CURRENT_TIMESTAMP)"
    )
    return conn


def remember_fact(fact: str) -> str:
    """Remembers something the user tells Jarvis to remember -- a
    preference, a fact about them, an instruction for how they like things
    done -- so it's still known the next time Jarvis runs, not just for
    the rest of this conversation.

    Args:
        fact: The exact thing to remember, in plain words, e.g. "I prefer
            meetings after 2pm" or "my sister's name is Priya".
    """
    decision = _MEMORY_POLICY.inspect(fact)
    if not decision.allowed:
        return "I didn't store that because durable memory cannot contain secrets, empty text, or oversized content."
    fact = decision.sanitized
    conn = _connect()
    try:
        cur = conn.execute("INSERT INTO facts (fact) VALUES (?)", (fact,))
        conn.commit()
        new_id = cur.lastrowid
    finally:
        conn.close()
    # 2026-07-21: also index the fact for semantic recall (best-effort; a no-op
    # if Ollama/embeddings aren't available -- keyword recall still works).
    try:
        import semantic_memory
        semantic_memory.index_fact(new_id, fact)
    except Exception:
        pass
    return f"Got it, I'll remember: {fact}"


def recall_facts(query: str = "") -> str:
    """Recalls things Jarvis has previously been told to remember. Call
    this before saying you don't know something about the user -- you may
    have been told in an earlier session.

    Args:
        query: A word or phrase to search remembered facts for. Leave
            blank to list everything remembered.
    """
    # 2026-07-21: semantic recall first -- matches meaning, not just words
    # ("what car do I drive" finds "my vehicle is a blue Civic"). Falls through
    # to the keyword search below if embeddings aren't available or find nothing.
    if query.strip():
        try:
            import semantic_memory
            hits = semantic_memory.search_facts(query.strip())
            if hits:
                return "; ".join(hits)
        except Exception:
            pass

    conn = _connect()
    try:
        if query.strip():
            rows = conn.execute(
                "SELECT fact FROM facts WHERE fact LIKE ? ORDER BY id DESC",
                (f"%{query.strip()}%",),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT fact FROM facts ORDER BY id DESC LIMIT 30"
            ).fetchall()
    finally:
        conn.close()

    if not rows:
        return (
            f"I don't have anything remembered about '{query}'."
            if query.strip() else "I don't have anything remembered yet."
        )
    return "; ".join(r[0] for r in rows)


def remember_procedure(name: str, steps: str) -> str:
    """Saves a named, multi-step procedure the user just taught Jarvis how
    to do -- use this whenever the user says something like "learn to do
    X", "to do X, first... then...", or walks through a sequence of steps
    for accomplishing a task they want you to remember for next time.
    Overwrites any existing procedure with the same name.

    Args:
        name: A short name for the task, e.g. "open assignments" or
            "start my study session" -- this is what the user will say
            later to trigger it.
        steps: The steps to follow, in plain language, e.g. "1. Open the
            Claude assignments folder. 2. Tell me what's due soon in a
            short summary." Write it clearly enough that you (Jarvis)
            could follow it yourself later using your other tools.
    """
    name_decision = _MEMORY_POLICY.inspect(name)
    steps_decision = _MEMORY_POLICY.inspect(steps)
    if not name_decision.allowed or not steps_decision.allowed:
        return "I didn't store that procedure because durable memory cannot contain secrets, empty text, or oversized content."
    name = name_decision.sanitized
    steps = steps_decision.sanitized
    conn = _connect()
    try:
        conn.execute("DELETE FROM procedures WHERE name = ?", (name.strip().lower(),))
        conn.execute(
            "INSERT INTO procedures (name, steps) VALUES (?, ?)",
            (name.strip().lower(), steps),
        )
        conn.commit()
    finally:
        conn.close()
    return f"Learned it. Next time you say '{name}', I'll: {steps}"


def recall_procedure(name: str) -> str:
    """Looks up a previously taught procedure by name or a close keyword
    match. Call this BEFORE attempting any request that sounds like it
    might be something the user taught you before, especially multi-step
    or unusual requests -- if a procedure is found, follow its steps using
    your other tools instead of improvising a different approach.

    Args:
        name: The task name or a keyword guess at what it might be called.
    """
    conn = _connect()
    try:
        exact = conn.execute(
            "SELECT steps FROM procedures WHERE name = ?", (name.strip().lower(),)
        ).fetchone()
        if exact:
            return exact[0]
        fuzzy = conn.execute(
            "SELECT name, steps FROM procedures WHERE name LIKE ? OR steps LIKE ? LIMIT 1",
            (f"%{name.strip()}%", f"%{name.strip()}%"),
        ).fetchone()
    finally:
        conn.close()
    if fuzzy:
        return f"(closest match: '{fuzzy[0]}') {fuzzy[1]}"
    return f"No procedure taught for '{name}' yet -- proceed normally, or ask if the user wants to teach you one."


def list_procedures() -> str:
    """Lists the names of every procedure the user has taught Jarvis so far."""
    conn = _connect()
    try:
        rows = conn.execute("SELECT name FROM procedures ORDER BY name").fetchall()
    finally:
        conn.close()
    if not rows:
        return "No procedures taught yet."
    return ", ".join(r[0] for r in rows)


def forget_fact(fact_snippet: str) -> str:
    """Forgets previously remembered fact(s) matching a word or phrase --
    use when the user says something like "forget that" or corrects
    something you remembered wrong.

    Args:
        fact_snippet: A word or phrase identifying which remembered fact(s)
            to delete.
    """
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT id FROM facts WHERE fact LIKE ?", (f"%{fact_snippet}%",)
        ).fetchall()
        if not rows:
            return f"I couldn't find anything remembered matching '{fact_snippet}'."
        if not voice.confirm(
            f"Permanently forget {len(rows)} fact(s) matching '{fact_snippet}'?"
        ):
            return "Memory deletion was not confirmed, so nothing was forgotten."
        ids = ",".join(str(r[0]) for r in rows)
        conn.execute(f"DELETE FROM facts WHERE id IN ({ids})")
        conn.commit()
        return f"Forgot {len(rows)} matching thing(s)."
    finally:
        conn.close()


def recent_facts(limit: int = 5) -> list:
    """Returns the most recently remembered facts, newest first -- plain
    Python list, not a spoken-sentence string (that's recall_facts's job).
    2026-07-10: used by context.py to give Jarvis a little standing
    background on the user every turn, automatically, instead of it only
    knowing things when it thinks to call recall_facts itself -- this is
    what makes it actually use memory to fill in vague requests rather
    than just having memory available if it remembers to ask."""
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT fact FROM facts ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    finally:
        conn.close()
    return [r[0] for r in rows]


def remember_preference(key: str, value: str, namespace: str = "general") -> str:
    """Stores an explicit user preference so it survives a restart.

    Args:
        key: Stable preference name, such as "response_length".
        value: The user's preferred value.
        namespace: Optional group such as "general" or "ui".
    """
    try:
        preference = get_manager().set_preference(namespace, key, value)
    except ValueError as exc:
        return str(exc)
    return f"Remembered preference {preference.namespace}.{preference.key}: {preference.value}"


def recall_preference(key: str, namespace: str = "general") -> str:
    """Reads one explicit preference from durable memory."""
    preference = get_manager().get_preference(namespace, key)
    if preference is None:
        return f"No preference stored for {namespace}.{key}."
    return preference.value


def set_dashboard_preference(mode: str) -> str:
    """Sets the safe dashboard mode JARVIS should restore on future starts.

    Args:
        mode: One of "minimized", "full_dashboard", or "orb".
    """
    normalized = mode.strip().lower().replace(" ", "_")
    aliases = {"shown": "full_dashboard", "full": "full_dashboard", "mini": "orb"}
    normalized = aliases.get(normalized, normalized)
    if normalized not in {"minimized", "full_dashboard", "orb"}:
        return "Dashboard startup mode must be minimized, full_dashboard, or orb."
    get_manager().set_preference("ui", "dashboard_startup_mode", normalized)
    return f"Dashboard startup preference set to {normalized}."


def recall_dashboard_preference() -> str:
    """Returns the stored dashboard startup mode."""
    preference = get_manager().get_preference("ui", "dashboard_startup_mode")
    return preference.value if preference else "minimized"


def remember_project(name: str, summary: str, make_active: bool = True) -> str:
    """Creates or updates durable project context.

    Args:
        name: Stable project name.
        summary: Current goal, constraints, and useful next-step context.
        make_active: Whether this becomes the context used for new requests.
    """
    try:
        project = get_manager().remember_project(name, summary, make_active=make_active)
    except ValueError as exc:
        return str(exc)
    state = "active" if project.is_active else "saved"
    return f"Project '{project.name}' is {state}: {project.summary}"


def activate_project(name_or_id: str) -> str:
    """Makes one saved project the active durable context."""
    project = get_manager().set_active_project(name_or_id)
    if project is None:
        return f"No saved project matched '{name_or_id}'."
    return f"Active project is now '{project.name}': {project.summary}"


def recall_active_project() -> str:
    """Returns the currently active project's restart-safe context."""
    project = get_manager().get_active_project()
    if project is None:
        return "No active project is stored."
    return f"{project.name}: {project.summary}"


def remember_correction(subject: str, corrected_value: str, previous_value: str = "unknown") -> str:
    """Records an explicit correction so the prior mistake is not repeated."""
    try:
        correction = get_manager().record_correction(subject, previous_value, corrected_value)
    except ValueError as exc:
        return str(exc)
    return f"Recorded correction for {correction.subject}: {correction.corrected_value}"


def propose_memory_candidate(content: str, kind: str = "fact", source: str = "conversation") -> str:
    """Queues a non-secret memory candidate for later user review."""
    candidate = get_manager().propose_candidate(kind, content, source=source)
    if candidate.identifier is None:
        return "Memory candidate rejected by storage policy; nothing was saved."
    return f"Queued {candidate.identifier} for review."


def search_memory(query: str = "", kind: str = "") -> str:
    """Keyword-searches stored memory and returns exact IDs for view/delete."""
    items = get_manager().search(query, kind=kind, limit=20)
    if not items:
        return "No matching memory found."
    return "\n".join(
        f"{item.identifier} [{item.kind.value}] {item.title}: {item.content}"
        for item in items
    )


def view_memory(identifier: str) -> str:
    """Views one memory by an exact identifier returned by search_memory."""
    item = get_manager().view(identifier)
    if item is None:
        return f"No active memory exists with ID {identifier}."
    return f"{item.identifier} [{item.kind.value}] {item.title}: {item.content}"


def delete_memory(identifier: str) -> str:
    """Deletes exactly one memory by ID; never performs a broad fuzzy delete."""
    item = get_manager().view(identifier)
    if item is None:
        return f"No active memory exists with ID {identifier}."
    if not voice.confirm(
        f"Permanently delete memory {identifier}, titled '{item.title}'?"
    ):
        return "Memory deletion was not confirmed, so nothing was deleted."
    if get_manager().delete(identifier):
        return f"Deleted memory {identifier}."
    return f"No active memory exists with ID {identifier}."


def active_project_context() -> str:
    """Internal compact context used by context.snapshot()."""
    project = get_manager().get_active_project()
    if project is None:
        return ""
    return f"{project.name}: {project.summary}"
