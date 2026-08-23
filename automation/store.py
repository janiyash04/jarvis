"""Versioned SQLite persistence for inspectable routines and run history."""

from pathlib import Path
import json
import sqlite3
import threading

from .models import Routine, RoutineExecution, RoutineSuggestion, SuggestionStatus


class AutomationStore:
    def __init__(self, db_path: str | Path):
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(self.db_path, check_same_thread=False, timeout=5)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA busy_timeout = 5000")
        if self.db_path != ":memory:":
            self._connection.execute("PRAGMA journal_mode = WAL")
        self._migrate()

    def _migrate(self) -> None:
        statements = (
            """CREATE TABLE IF NOT EXISTS automation_schema_migrations (
                version INTEGER PRIMARY KEY, applied_at TEXT DEFAULT CURRENT_TIMESTAMP)""",
            """CREATE TABLE IF NOT EXISTS automation_routines (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                payload_json TEXT NOT NULL,
                enabled INTEGER NOT NULL,
                approved INTEGER NOT NULL,
                revision INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                deleted_at TEXT)""",
            """CREATE TABLE IF NOT EXISTS automation_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                routine_id TEXT NOT NULL,
                status TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                started_at TEXT NOT NULL,
                completed_at TEXT NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS automation_suggestions (
                signature TEXT PRIMARY KEY,
                tools_json TEXT NOT NULL,
                occurrences INTEGER NOT NULL,
                status TEXT NOT NULL,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP)""",
            "CREATE INDEX IF NOT EXISTS idx_automation_routines_enabled ON automation_routines(enabled, approved, deleted_at)",
            "CREATE INDEX IF NOT EXISTS idx_automation_runs_routine ON automation_runs(routine_id, id DESC)",
        )
        with self._lock:
            for statement in statements:
                self._connection.execute(statement)
            self._connection.execute(
                "INSERT OR IGNORE INTO automation_schema_migrations(version) VALUES (1)"
            )
            self._connection.commit()

    def save_routine(self, routine: Routine) -> Routine:
        payload = json.dumps(routine.as_dict(), ensure_ascii=False, sort_keys=True)
        with self._lock:
            self._connection.execute(
                """INSERT INTO automation_routines(
                       id, name, payload_json, enabled, approved, revision, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                       name = excluded.name,
                       payload_json = excluded.payload_json,
                       enabled = excluded.enabled,
                       approved = excluded.approved,
                       revision = excluded.revision,
                       updated_at = excluded.updated_at,
                       deleted_at = NULL""",
                (
                    routine.routine_id, routine.name, payload, int(routine.enabled),
                    int(routine.user_approved), routine.revision, routine.created_at, routine.updated_at,
                ),
            )
            self._connection.commit()
        return routine

    def get_routine(self, identifier_or_name: str) -> Routine | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT payload_json FROM automation_routines WHERE deleted_at IS NULL AND (id = ? OR name = ? COLLATE NOCASE)",
                (identifier_or_name, identifier_or_name),
            ).fetchone()
        return Routine.from_dict(json.loads(row["payload_json"])) if row else None

    def list_routines(self, *, enabled_only: bool = False) -> tuple[Routine, ...]:
        where = "WHERE deleted_at IS NULL"
        if enabled_only:
            where += " AND enabled = 1 AND approved = 1"
        with self._lock:
            rows = self._connection.execute(
                f"SELECT payload_json FROM automation_routines {where} ORDER BY name"
            ).fetchall()
        return tuple(Routine.from_dict(json.loads(row["payload_json"])) for row in rows)

    def record_run(self, execution: RoutineExecution) -> None:
        payload = json.dumps(
            {"steps": [step.as_dict() for step in execution.steps]},
            ensure_ascii=False,
            sort_keys=True,
        )
        with self._lock:
            self._connection.execute(
                "INSERT INTO automation_runs(routine_id, status, payload_json, started_at, completed_at) VALUES (?, ?, ?, ?, ?)",
                (execution.routine_id, execution.status.value, payload, execution.started_at, execution.completed_at),
            )
            self._connection.commit()

    def observe_signature(self, signature: str, tool_names: tuple[str, ...]) -> RoutineSuggestion:
        with self._lock:
            row = self._connection.execute(
                "SELECT occurrences, status FROM automation_suggestions WHERE signature = ?",
                (signature,),
            ).fetchone()
            if row is None:
                occurrences = 1
                status = SuggestionStatus.OBSERVING
                self._connection.execute(
                    "INSERT INTO automation_suggestions(signature, tools_json, occurrences, status) VALUES (?, ?, ?, ?)",
                    (signature, json.dumps(tool_names), occurrences, status.value),
                )
            else:
                occurrences = int(row["occurrences"]) + 1
                status = SuggestionStatus(row["status"])
                self._connection.execute(
                    "UPDATE automation_suggestions SET occurrences = ?, updated_at = CURRENT_TIMESTAMP WHERE signature = ?",
                    (occurrences, signature),
                )
            self._connection.commit()
        return RoutineSuggestion(signature, tool_names, occurrences, status)

    def set_suggestion_status(self, signature: str, status: SuggestionStatus) -> bool:
        with self._lock:
            cursor = self._connection.execute(
                "UPDATE automation_suggestions SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE signature = ?",
                (status.value, signature),
            )
            self._connection.commit()
        return cursor.rowcount == 1

    def close(self) -> None:
        with self._lock:
            self._connection.close()
