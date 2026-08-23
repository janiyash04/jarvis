"""
Persistent task/reminder store -- 2026-07-11 (blueprint Block 20).

reminders.py used in-memory threading.Timers, so every pending reminder was
lost on restart (called out honestly in its own docstring as the next thing to
fix). This is that fix: a tiny SQLite layer (jarvis_tasks.db) that reminders.py
writes every reminder to, so a restart/crash/sleep can't lose them -- on boot,
reminders.reload_pending() reads this table and reschedules everything that
hasn't fired yet.

Deliberately plain SQLite (stdlib), not APScheduler: the scheduling itself
stays as reminders.py's threading.Timers (which already work); this module
only adds durable STORAGE behind them. That keeps the dependency footprint at
zero and the moving parts minimal, consistent with the rest of v1.
"""

import datetime
import sqlite3
from pathlib import Path

_DB_PATH = Path(__file__).parent / "jarvis_tasks.db"


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_DB_PATH)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS reminders ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "message TEXT NOT NULL, "
        "due_at TEXT NOT NULL, "
        "fired INTEGER NOT NULL DEFAULT 0, "
        "created_at TEXT DEFAULT CURRENT_TIMESTAMP)"
    )
    return conn


def add(message: str, due_at: datetime.datetime) -> int:
    """Stores a reminder and returns its permanent id (used as the reminder
    number the user sees, so it stays stable across a restart)."""
    conn = _connect()
    try:
        cur = conn.execute(
            "INSERT INTO reminders (message, due_at) VALUES (?, ?)",
            (message, due_at.isoformat()),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def mark_fired(rid: int) -> None:
    conn = _connect()
    try:
        conn.execute("UPDATE reminders SET fired = 1 WHERE id = ?", (int(rid),))
        conn.commit()
    finally:
        conn.close()


def remove(rid: int) -> None:
    conn = _connect()
    try:
        conn.execute("DELETE FROM reminders WHERE id = ?", (int(rid),))
        conn.commit()
    finally:
        conn.close()


def pending() -> list:
    """Returns not-yet-fired reminders as a list of (id, message, due_at
    datetime), soonest first. Rows with an unparseable timestamp are skipped
    rather than crashing the caller."""
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT id, message, due_at FROM reminders WHERE fired = 0 ORDER BY due_at"
        ).fetchall()
    finally:
        conn.close()
    out = []
    for rid, message, due in rows:
        try:
            out.append((int(rid), message, datetime.datetime.fromisoformat(due)))
        except Exception:
            continue
    return out
