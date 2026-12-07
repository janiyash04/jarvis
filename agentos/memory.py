"""Long-term memory (SQLite FTS5 full-text search) and short-term context trimming."""
from __future__ import annotations

import json
import re
import time
from typing import Any

from .db import DB

_WORD = re.compile(r"\w+", re.UNICODE)


class MemoryStore:
    """Searchable long-term memory shared by all agents. Free, local, no embeddings needed."""

    def __init__(self, db: DB):
        self.db = db

    def remember(self, content: str, tags: str = "", pid: int | None = None) -> int:
        cur = self.db.execute(
            "INSERT INTO memory(content, tags, pid, ts) VALUES (?, ?, ?, ?)",
            (content, tags, pid, time.time()),
        )
        return int(cur.lastrowid)

    def recall(self, query: str, k: int = 5) -> list[dict[str, Any]]:
        words = _WORD.findall(query.lower())
        if not words:
            return self.recent(k)
        fts = " OR ".join(f'"{w}"' for w in words[:32])
        return self.db.query(
            "SELECT rowid AS id, content, tags, pid, ts FROM memory "
            "WHERE memory MATCH ? ORDER BY bm25(memory) LIMIT ?",
            (fts, k),
        )

    def recent(self, k: int = 10) -> list[dict[str, Any]]:
        return self.db.query(
            "SELECT rowid AS id, content, tags, pid, ts FROM memory ORDER BY ts DESC LIMIT ?", (k,)
        )

    def forget(self, memory_id: int) -> bool:
        return self.db.execute("DELETE FROM memory WHERE rowid = ?", (memory_id,)).rowcount > 0


def _msg_chars(m: dict[str, Any]) -> int:
    return len(m.get("content") or "") + len(json.dumps(m.get("tool_calls") or []))


def trim_context(messages: list[dict[str, Any]], char_limit: int) -> list[dict[str, Any]]:
    """Keep the first message (the goal) and as many recent messages as fit.

    Never starts the kept tail on a 'tool' message, so every tool result still
    follows the assistant message that requested it.
    """
    if not messages:
        return messages
    total = sum(_msg_chars(m) for m in messages)
    if total <= char_limit:
        return messages
    head, rest = messages[0], messages[1:]
    budget = char_limit - _msg_chars(head) - 200
    tail: list[dict[str, Any]] = []
    used = 0
    for m in reversed(rest):
        c = _msg_chars(m)
        if used + c > budget and tail:
            break
        tail.insert(0, m)
        used += c
    while tail and tail[0].get("role") == "tool":
        tail.pop(0)
    note = {"role": "user", "content": f"[{len(rest) - len(tail)} earlier messages trimmed to fit context]"}
    if tail and tail[0].get("role") == "user":
        tail[0] = {**tail[0], "content": note["content"] + "\n" + (tail[0].get("content") or "")}
        return [head] + tail
    # Keep roles alternating: head is a user turn, so put the note inside it.
    head = {**head, "content": (head.get("content") or "") + "\n\n" + note["content"]}
    return [head] + tail
