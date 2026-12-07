"""Seeds long-term memory from profile/about_me.md -- 2026-10-08.

The profile is already injected into every prompt (prompts/loader.py). This
also copies its "## Facts" lines into the facts table once, so they show up in
recall/search and get semantic vectors like anything else JARVIS remembers.

Idempotent: a line already stored (case/whitespace-insensitive) is skipped, so
running it on every startup only ever adds what you newly wrote.
"""

from __future__ import annotations

from pathlib import Path
import re
import sqlite3

PROFILE_PATH = Path(__file__).parent / "profile" / "about_me.md"


def profile_facts(path: Path = PROFILE_PATH) -> list[str]:
    """The bullet lines under '## Facts', placeholders ('___') excluded."""
    try:
        text = path.read_text(encoding="utf-8")
    except Exception:
        return []
    facts: list[str] = []
    in_facts = False
    for line in text.splitlines():
        if line.startswith("## "):
            in_facts = line.strip().lower() == "## facts"
            continue
        if in_facts and line.strip().startswith("- "):
            fact = line.strip()[2:].strip()
            if fact and "___" not in fact:
                facts.append(fact)
    return facts


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower()).rstrip(".")


def _existing(db_path: Path) -> set[str]:
    try:
        conn = sqlite3.connect(db_path)
        try:
            rows = conn.execute("SELECT fact FROM facts").fetchall()
        finally:
            conn.close()
    except Exception:
        return set()
    return {_norm(r[0]) for r in rows if r and r[0]}


def seed_memory(path: Path = PROFILE_PATH, remember=None, db_path: Path | None = None) -> int:
    """Store profile facts not already in memory. Returns how many were added."""
    facts = profile_facts(path)
    if not facts:
        return 0
    if remember is None or db_path is None:
        import memory
        remember = remember or memory.remember_fact
        db_path = db_path or memory._DB_PATH
    known = _existing(db_path)
    added = 0
    for fact in facts:
        if _norm(fact) in known:
            continue
        reply = remember(fact)
        if isinstance(reply, str) and reply.startswith("Got it"):
            added += 1
            known.add(_norm(fact))
    return added
