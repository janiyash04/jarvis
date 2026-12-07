"""SQLite storage: process table, audit log, approvals, long-term memory, timers."""
from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS processes (
    pid       INTEGER PRIMARY KEY AUTOINCREMENT,
    parent    INTEGER,
    profile   TEXT NOT NULL,
    goal      TEXT NOT NULL,
    state     TEXT NOT NULL,
    priority  INTEGER NOT NULL DEFAULT 5,
    depth     INTEGER NOT NULL DEFAULT 0,
    steps     INTEGER NOT NULL DEFAULT 0,
    result    TEXT,
    error     TEXT,
    messages  TEXT NOT NULL DEFAULT '[]',
    created   REAL NOT NULL,
    updated   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_proc_state ON processes(state);
CREATE INDEX IF NOT EXISTS idx_proc_parent ON processes(parent);

CREATE TABLE IF NOT EXISTS audit (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    ts    REAL NOT NULL,
    pid   INTEGER,
    kind  TEXT NOT NULL,
    data  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_pid ON audit(pid);

CREATE TABLE IF NOT EXISTS approvals (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    pid      INTEGER NOT NULL,
    tool     TEXT NOT NULL,
    args     TEXT NOT NULL,
    status   TEXT NOT NULL,
    created  REAL NOT NULL,
    decided  REAL
);

CREATE VIRTUAL TABLE IF NOT EXISTS memory USING fts5(
    content, tags, pid UNINDEXED, ts UNINDEXED
);

CREATE TABLE IF NOT EXISTS timers (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    name      TEXT NOT NULL,
    profile   TEXT NOT NULL,
    goal      TEXT NOT NULL,
    interval  REAL NOT NULL,
    next_run  REAL NOT NULL,
    once      INTEGER NOT NULL DEFAULT 0,
    enabled   INTEGER NOT NULL DEFAULT 1
);
"""


class DB:
    """Thread-safe thin wrapper over one SQLite connection."""

    def __init__(self, path: Path | str):
        self.path = str(path)
        self.conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            if self.path != ":memory:":
                self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA busy_timeout=5000")
            self.conn.executescript(SCHEMA)

    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        with self.lock:
            return self.conn.execute(sql, params)

    def query(self, sql: str, params: tuple | dict = ()) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def one(self, sql: str, params: tuple | dict = ()) -> dict[str, Any] | None:
        with self.lock:
            row = self.conn.execute(sql, params).fetchone()
            return dict(row) if row else None

    def close(self) -> None:
        with self.lock:
            self.conn.close()
