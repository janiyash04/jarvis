"""Versioned SQLite storage that leaves all legacy JARVIS tables intact."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import threading


_NOW = "STRFTIME('%Y-%m-%dT%H:%M:%fZ', 'now')"

_MIGRATIONS: tuple[tuple[int, tuple[str, ...]], ...] = (
    (
        1,
        (
            f"""CREATE TABLE IF NOT EXISTS memory_sessions (
                session_id TEXT PRIMARY KEY,
                source TEXT NOT NULL DEFAULT 'runtime',
                started_at TEXT NOT NULL DEFAULT ({_NOW}),
                ended_at TEXT
            )""",
            f"""CREATE TABLE IF NOT EXISTS memory_turns_v2 (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                role TEXT NOT NULL,
                text TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'assistant',
                created_at TEXT NOT NULL DEFAULT ({_NOW}),
                deleted_at TEXT,
                FOREIGN KEY(session_id) REFERENCES memory_sessions(session_id)
            )""",
            f"""CREATE TABLE IF NOT EXISTS session_summaries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL UNIQUE,
                summary TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'automatic',
                created_at TEXT NOT NULL DEFAULT ({_NOW}),
                updated_at TEXT NOT NULL DEFAULT ({_NOW}),
                deleted_at TEXT,
                FOREIGN KEY(session_id) REFERENCES memory_sessions(session_id)
            )""",
            f"""CREATE TABLE IF NOT EXISTS preferences (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                namespace TEXT NOT NULL,
                key TEXT NOT NULL,
                value TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'user',
                created_at TEXT NOT NULL DEFAULT ({_NOW}),
                updated_at TEXT NOT NULL DEFAULT ({_NOW}),
                deleted_at TEXT,
                UNIQUE(namespace, key)
            )""",
            f"""CREATE TABLE IF NOT EXISTS preference_revisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                preference_id INTEGER NOT NULL,
                old_value TEXT NOT NULL,
                new_value TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT 'updated',
                created_at TEXT NOT NULL DEFAULT ({_NOW}),
                FOREIGN KEY(preference_id) REFERENCES preferences(id)
            )""",
            f"""CREATE TABLE IF NOT EXISTS memory_projects (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                summary TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                is_active INTEGER NOT NULL DEFAULT 0 CHECK(is_active IN (0, 1)),
                created_at TEXT NOT NULL DEFAULT ({_NOW}),
                updated_at TEXT NOT NULL DEFAULT ({_NOW}),
                deleted_at TEXT
            )""",
            f"""CREATE TABLE IF NOT EXISTS memory_procedures (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                steps TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'user',
                created_at TEXT NOT NULL DEFAULT ({_NOW}),
                updated_at TEXT NOT NULL DEFAULT ({_NOW}),
                deleted_at TEXT
            )""",
            f"""CREATE TABLE IF NOT EXISTS memory_corrections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject TEXT NOT NULL,
                previous_value TEXT NOT NULL,
                corrected_value TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'user',
                created_at TEXT NOT NULL DEFAULT ({_NOW}),
                deleted_at TEXT
            )""",
            f"""CREATE TABLE IF NOT EXISTS memory_candidates (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                content TEXT NOT NULL,
                source TEXT NOT NULL,
                decision TEXT NOT NULL DEFAULT 'pending',
                reason TEXT NOT NULL DEFAULT 'awaiting_review',
                created_at TEXT NOT NULL DEFAULT ({_NOW}),
                reviewed_at TEXT,
                deleted_at TEXT
            )""",
        ),
    ),
    (
        2,
        (
            "CREATE INDEX IF NOT EXISTS idx_memory_turns_session_created ON memory_turns_v2(session_id, created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_memory_turns_created ON memory_turns_v2(created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_preferences_lookup ON preferences(namespace, key, deleted_at)",
            "CREATE INDEX IF NOT EXISTS idx_projects_active ON memory_projects(is_active, deleted_at)",
            "CREATE INDEX IF NOT EXISTS idx_memory_candidates_decision ON memory_candidates(decision, deleted_at)",
        ),
    ),
)


class SQLiteMemoryStore:
    """Owns one thread-safe SQLite connection and applies additive migrations."""

    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(
            self.db_path,
            check_same_thread=False,
            timeout=5.0,
        )
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA busy_timeout = 5000")
        if self.db_path != ":memory:":
            self._connection.execute("PRAGMA journal_mode = WAL")
        self._migrate()

    def _migrate(self) -> None:
        with self._lock:
            self._connection.execute(
                f"""CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    applied_at TEXT NOT NULL DEFAULT ({_NOW})
                )"""
            )
            applied = {
                int(row[0])
                for row in self._connection.execute(
                    "SELECT version FROM schema_migrations"
                ).fetchall()
            }
            for version, statements in _MIGRATIONS:
                if version in applied:
                    continue
                try:
                    for statement in statements:
                        self._connection.execute(statement)
                    self._connection.execute(
                        "INSERT INTO schema_migrations(version) VALUES (?)",
                        (version,),
                    )
                    self._connection.commit()
                except Exception:
                    self._connection.rollback()
                    raise

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                self._connection.execute("BEGIN IMMEDIATE")
                yield self._connection
                self._connection.commit()
            except Exception:
                self._connection.rollback()
                raise

    def fetchone(self, sql: str, parameters: tuple[object, ...] = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._connection.execute(sql, parameters).fetchone()

    def fetchall(self, sql: str, parameters: tuple[object, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._connection.execute(sql, parameters).fetchall()

    def table_exists(self, name: str) -> bool:
        row = self.fetchone(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (name,),
        )
        return row is not None

    @property
    def schema_version(self) -> int:
        row = self.fetchone("SELECT COALESCE(MAX(version), 0) AS version FROM schema_migrations")
        return int(row["version"]) if row else 0

    def close(self) -> None:
        with self._lock:
            self._connection.close()
