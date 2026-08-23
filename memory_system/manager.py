"""Compatibility-first manager for JARVIS's durable memory."""

from datetime import datetime, timezone
from uuid import uuid4

from performance.decorators import tracked

from .models import (
    CandidateDecision,
    ConversationTurn,
    Correction,
    MemoryCandidate,
    MemoryItem,
    MemoryKind,
    Preference,
    ProcedureMemory,
    ProjectMemory,
    SessionSummary,
)
from .policy import MemoryPolicy
from .store import SQLiteMemoryStore


class MemoryManager:
    """Provides typed memory operations without exposing SQLite to callers."""

    def __init__(
        self,
        store: SQLiteMemoryStore,
        policy: MemoryPolicy | None = None,
        *,
        max_turns: int = 500,
    ):
        self.store = store
        self.policy = policy or MemoryPolicy()
        self.max_turns = max(1, int(max_turns))
        self._active_session_id: str | None = None

    def close(self) -> None:
        self.store.close()

    def start_session(self, session_id: str | None = None, *, source: str = "runtime") -> str:
        session_id = session_id or f"session_{uuid4().hex}"
        with self.store.transaction() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO memory_sessions(session_id, source) VALUES (?, ?)",
                (session_id, source),
            )
        self._active_session_id = session_id
        return session_id

    def _ensure_session(self, session_id: str | None = None) -> str:
        return self.start_session(session_id or self._active_session_id)

    def log_turn(
        self,
        role: str,
        text: str,
        *,
        session_id: str | None = None,
        source: str = "assistant",
    ) -> ConversationTurn | None:
        normalized_role = role.strip().lower()
        if normalized_role not in {"user", "model", "assistant", "system"}:
            raise ValueError("Conversation role must be user, model, assistant, or system")
        safe_text = self.policy.sanitize_conversation(text)
        if not safe_text:
            return None
        active_session = self._ensure_session(session_id)
        with self.store.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO memory_turns_v2(session_id, role, text, source) VALUES (?, ?, ?, ?)",
                (active_session, normalized_role, safe_text, source),
            )
            row_id = int(cursor.lastrowid)
            conn.execute(
                "UPDATE memory_turns_v2 SET deleted_at = STRFTIME('%Y-%m-%dT%H:%M:%fZ', 'now') "
                "WHERE deleted_at IS NULL AND id NOT IN "
                "(SELECT id FROM memory_turns_v2 WHERE deleted_at IS NULL ORDER BY id DESC LIMIT ?)",
                (self.max_turns,),
            )
            row = conn.execute(
                "SELECT id, session_id, role, text, created_at FROM memory_turns_v2 WHERE id = ?",
                (row_id,),
            ).fetchone()
        return self._turn_from_row(row, "turn")

    def recent_turns(self, limit: int = 24) -> list[ConversationTurn]:
        limit = max(1, min(int(limit), 500))
        selects = [
            "SELECT id, session_id, role, text, created_at, 1 AS source_rank, 'turn' AS prefix "
            "FROM memory_turns_v2 WHERE deleted_at IS NULL"
        ]
        if self.store.table_exists("conversation_turns"):
            selects.append(
                "SELECT id, NULL AS session_id, role, text, created_at, 0 AS source_rank, "
                "'legacy-turn' AS prefix FROM conversation_turns"
            )
        sql = (
            "SELECT id, session_id, role, text, created_at, prefix FROM ("
            + " UNION ALL ".join(selects)
            + ") ORDER BY created_at DESC, source_rank DESC, id DESC LIMIT ?"
        )
        rows = self.store.fetchall(sql, (limit,))
        return [self._turn_from_row(row, row["prefix"]) for row in reversed(rows)]

    @staticmethod
    def _turn_from_row(row, prefix: str) -> ConversationTurn:
        return ConversationTurn(
            identifier=f"{prefix}:{row['id']}",
            session_id=row["session_id"],
            role=row["role"],
            text=row["text"],
            created_at=row["created_at"],
        )

    def save_session_summary(
        self,
        session_id: str,
        summary: str,
        *,
        source: str = "automatic",
    ) -> SessionSummary:
        safe_summary = self.policy.require_safe(summary)
        self.start_session(session_id)
        with self.store.transaction() as conn:
            conn.execute(
                """INSERT INTO session_summaries(session_id, summary, source)
                   VALUES (?, ?, ?)
                   ON CONFLICT(session_id) DO UPDATE SET
                     summary = excluded.summary,
                     source = excluded.source,
                     updated_at = STRFTIME('%Y-%m-%dT%H:%M:%fZ', 'now'),
                     deleted_at = NULL""",
                (session_id, safe_summary, source),
            )
            row = conn.execute(
                "SELECT id, session_id, summary, created_at FROM session_summaries WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return SessionSummary(f"summary:{row['id']}", row["session_id"], row["summary"], row["created_at"])

    def end_session(self, session_id: str | None = None, *, summary: str | None = None) -> SessionSummary | None:
        session_id = session_id or self._active_session_id
        if not session_id:
            return None
        result = None
        if summary is None:
            rows = self.store.fetchall(
                "SELECT role, text FROM memory_turns_v2 WHERE session_id = ? AND deleted_at IS NULL "
                "ORDER BY id DESC LIMIT 12",
                (session_id,),
            )
            snippets = [f"{row['role']}: {row['text'][:240]}" for row in reversed(rows)]
            summary = " | ".join(snippets)[:3000]
        if summary and summary.strip():
            result = self.save_session_summary(session_id, summary)
        with self.store.transaction() as conn:
            conn.execute(
                "UPDATE memory_sessions SET ended_at = STRFTIME('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE session_id = ?",
                (session_id,),
            )
        if self._active_session_id == session_id:
            self._active_session_id = None
        return result

    def set_preference(
        self,
        namespace: str,
        key: str,
        value: str,
        *,
        source: str = "user",
        reason: str = "updated",
    ) -> Preference:
        namespace = self.policy.require_safe(namespace).lower()
        key = self.policy.require_safe(key).lower()
        value = self.policy.require_safe(value)
        with self.store.transaction() as conn:
            current = conn.execute(
                "SELECT id, value FROM preferences WHERE namespace = ? AND key = ?",
                (namespace, key),
            ).fetchone()
            if current is None:
                cursor = conn.execute(
                    "INSERT INTO preferences(namespace, key, value, source) VALUES (?, ?, ?, ?)",
                    (namespace, key, value, source),
                )
                row_id = int(cursor.lastrowid)
            else:
                row_id = int(current["id"])
                if current["value"] != value:
                    conn.execute(
                        "INSERT INTO preference_revisions(preference_id, old_value, new_value, reason) VALUES (?, ?, ?, ?)",
                        (row_id, current["value"], value, reason),
                    )
                conn.execute(
                    "UPDATE preferences SET value = ?, source = ?, updated_at = STRFTIME('%Y-%m-%dT%H:%M:%fZ', 'now'), deleted_at = NULL WHERE id = ?",
                    (value, source, row_id),
                )
            row = conn.execute(
                "SELECT * FROM preferences WHERE id = ?",
                (row_id,),
            ).fetchone()
        return self._preference_from_row(row)

    def get_preference(self, namespace: str, key: str) -> Preference | None:
        row = self.store.fetchone(
            "SELECT * FROM preferences WHERE namespace = ? AND key = ? AND deleted_at IS NULL",
            (namespace.strip().lower(), key.strip().lower()),
        )
        return self._preference_from_row(row) if row else None

    @staticmethod
    def _preference_from_row(row) -> Preference:
        return Preference(
            f"preference:{row['id']}", row["namespace"], row["key"], row["value"],
            row["source"], row["created_at"], row["updated_at"]
        )

    def remember_project(
        self,
        name: str,
        summary: str,
        *,
        status: str = "active",
        make_active: bool = True,
    ) -> ProjectMemory:
        name = self.policy.require_safe(name)
        summary = self.policy.require_safe(summary)
        status = self.policy.require_safe(status).lower()
        with self.store.transaction() as conn:
            current = conn.execute(
                "SELECT id FROM memory_projects WHERE name = ? COLLATE NOCASE",
                (name,),
            ).fetchone()
            if make_active:
                conn.execute("UPDATE memory_projects SET is_active = 0 WHERE is_active = 1")
            if current is None:
                project_id = f"project_{uuid4().hex}"
                conn.execute(
                    "INSERT INTO memory_projects(id, name, summary, status, is_active) VALUES (?, ?, ?, ?, ?)",
                    (project_id, name, summary, status, int(make_active)),
                )
            else:
                project_id = current["id"]
                conn.execute(
                    "UPDATE memory_projects SET summary = ?, status = ?, is_active = ?, updated_at = STRFTIME('%Y-%m-%dT%H:%M:%fZ', 'now'), deleted_at = NULL WHERE id = ?",
                    (summary, status, int(make_active), project_id),
                )
            row = conn.execute("SELECT * FROM memory_projects WHERE id = ?", (project_id,)).fetchone()
        return self._project_from_row(row)

    def set_active_project(self, identifier_or_name: str) -> ProjectMemory | None:
        with self.store.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM memory_projects WHERE deleted_at IS NULL AND (id = ? OR name = ? COLLATE NOCASE)",
                (identifier_or_name, identifier_or_name),
            ).fetchone()
            if row is None:
                return None
            conn.execute("UPDATE memory_projects SET is_active = 0 WHERE is_active = 1")
            conn.execute(
                "UPDATE memory_projects SET is_active = 1, updated_at = STRFTIME('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
                (row["id"],),
            )
            row = conn.execute("SELECT * FROM memory_projects WHERE id = ?", (row["id"],)).fetchone()
        return self._project_from_row(row)

    def get_active_project(self) -> ProjectMemory | None:
        row = self.store.fetchone(
            "SELECT * FROM memory_projects WHERE is_active = 1 AND deleted_at IS NULL ORDER BY updated_at DESC LIMIT 1"
        )
        return self._project_from_row(row) if row else None

    @staticmethod
    def _project_from_row(row) -> ProjectMemory:
        return ProjectMemory(
            row["id"], row["name"], row["summary"], row["status"], bool(row["is_active"]),
            row["created_at"], row["updated_at"]
        )

    def remember_procedure(self, name: str, steps: str, *, source: str = "user") -> ProcedureMemory:
        name = self.policy.require_safe(name)
        steps = self.policy.require_safe(steps)
        with self.store.transaction() as conn:
            conn.execute(
                """INSERT INTO memory_procedures(name, steps, source) VALUES (?, ?, ?)
                   ON CONFLICT(name) DO UPDATE SET
                     steps = excluded.steps,
                     source = excluded.source,
                     updated_at = STRFTIME('%Y-%m-%dT%H:%M:%fZ', 'now'),
                     deleted_at = NULL""",
                (name, steps, source),
            )
            row = conn.execute(
                "SELECT * FROM memory_procedures WHERE name = ? COLLATE NOCASE",
                (name,),
            ).fetchone()
        return ProcedureMemory(
            f"procedure:{row['id']}", row["name"], row["steps"], row["source"],
            row["created_at"], row["updated_at"]
        )

    def record_correction(
        self,
        subject: str,
        previous_value: str,
        corrected_value: str,
        *,
        source: str = "user",
    ) -> Correction:
        subject = self.policy.require_safe(subject)
        previous_value = self.policy.require_safe(previous_value)
        corrected_value = self.policy.require_safe(corrected_value)
        with self.store.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO memory_corrections(subject, previous_value, corrected_value, source) VALUES (?, ?, ?, ?)",
                (subject, previous_value, corrected_value, source),
            )
            row = conn.execute(
                "SELECT * FROM memory_corrections WHERE id = ?",
                (cursor.lastrowid,),
            ).fetchone()
        return Correction(
            f"correction:{row['id']}", row["subject"], row["previous_value"],
            row["corrected_value"], row["source"], row["created_at"]
        )

    def propose_candidate(self, kind: str, content: str, *, source: str) -> MemoryCandidate:
        decision = self.policy.inspect(content)
        if not decision.allowed:
            return MemoryCandidate(
                None, kind, "", source, CandidateDecision.REJECTED, decision.reason
            )
        with self.store.transaction() as conn:
            cursor = conn.execute(
                "INSERT INTO memory_candidates(kind, content, source) VALUES (?, ?, ?)",
                (kind, decision.sanitized, source),
            )
            row = conn.execute(
                "SELECT * FROM memory_candidates WHERE id = ?",
                (cursor.lastrowid,),
            ).fetchone()
        return MemoryCandidate(
            f"candidate:{row['id']}", row["kind"], row["content"], row["source"],
            CandidateDecision(row["decision"]), row["reason"], row["created_at"]
        )

    @tracked("memory", operation="search")
    def search(self, query: str = "", *, kind: str = "", limit: int = 30) -> list[MemoryItem]:
        needle = f"%{query.strip()}%"
        kind_filter = kind.strip().lower()
        items: list[MemoryItem] = []

        def wanted(candidate: MemoryKind) -> bool:
            return not kind_filter or candidate.value == kind_filter

        if wanted(MemoryKind.FACT) and self.store.table_exists("facts"):
            for row in self.store.fetchall(
                "SELECT id, fact, created_at FROM facts WHERE fact LIKE ?", (needle,)
            ):
                items.append(MemoryItem(f"legacy-fact:{row['id']}", MemoryKind.FACT, "fact", row["fact"], "legacy", row["created_at"]))
        if wanted(MemoryKind.PROCEDURE) and self.store.table_exists("procedures"):
            for row in self.store.fetchall(
                "SELECT id, name, steps, created_at FROM procedures WHERE name LIKE ? OR steps LIKE ?",
                (needle, needle),
            ):
                items.append(MemoryItem(f"legacy-procedure:{row['id']}", MemoryKind.PROCEDURE, row["name"], row["steps"], "legacy", row["created_at"]))
        specs = (
            (MemoryKind.PREFERENCE, "preferences", "id", "namespace || '.' || key", "value", "source", "deleted_at IS NULL"),
            (MemoryKind.PROJECT, "memory_projects", "id", "name", "summary", "'user'", "deleted_at IS NULL"),
            (MemoryKind.PROCEDURE, "memory_procedures", "id", "name", "steps", "source", "deleted_at IS NULL"),
            (MemoryKind.CORRECTION, "memory_corrections", "id", "subject", "corrected_value", "source", "deleted_at IS NULL"),
            (MemoryKind.SESSION_SUMMARY, "session_summaries", "id", "session_id", "summary", "source", "deleted_at IS NULL"),
            (MemoryKind.CANDIDATE, "memory_candidates", "id", "kind", "content", "source", "deleted_at IS NULL"),
            (MemoryKind.CONVERSATION, "memory_turns_v2", "id", "role", "text", "source", "deleted_at IS NULL"),
        )
        prefixes = {
            MemoryKind.PREFERENCE: "preference",
            MemoryKind.PROJECT: "project",
            MemoryKind.PROCEDURE: "procedure",
            MemoryKind.CORRECTION: "correction",
            MemoryKind.SESSION_SUMMARY: "summary",
            MemoryKind.CANDIDATE: "candidate",
            MemoryKind.CONVERSATION: "turn",
        }
        for memory_kind, table, id_expr, title_expr, content_expr, source_expr, active in specs:
            if not wanted(memory_kind):
                continue
            sql = (
                f"SELECT {id_expr} AS identifier, {title_expr} AS title, {content_expr} AS content, "
                f"{source_expr} AS source, created_at FROM {table} WHERE {active} "
                f"AND ({title_expr} LIKE ? OR {content_expr} LIKE ?)"
            )
            for row in self.store.fetchall(sql, (needle, needle)):
                items.append(MemoryItem(
                    f"{prefixes[memory_kind]}:{row['identifier']}", memory_kind, row["title"],
                    row["content"], row["source"], row["created_at"]
                ))
        if wanted(MemoryKind.CONVERSATION) and self.store.table_exists("conversation_turns"):
            for row in self.store.fetchall(
                "SELECT id, role, text, created_at FROM conversation_turns WHERE role LIKE ? OR text LIKE ?",
                (needle, needle),
            ):
                items.append(MemoryItem(f"legacy-turn:{row['id']}", MemoryKind.CONVERSATION, row["role"], row["text"], "legacy", row["created_at"]))
        items.sort(key=lambda item: (item.created_at, item.identifier), reverse=True)
        return items[: max(1, min(int(limit), 500))]

    def view(self, identifier: str) -> MemoryItem | None:
        return next((item for item in self.search("", limit=2000) if item.identifier == identifier), None)

    def delete(self, identifier: str) -> bool:
        try:
            prefix, raw_id = identifier.split(":", 1)
        except ValueError:
            return False
        hard_tables = {
            "legacy-fact": "facts",
            "legacy-procedure": "procedures",
            "legacy-turn": "conversation_turns",
        }
        soft_tables = {
            "preference": "preferences",
            "project": "memory_projects",
            "procedure": "memory_procedures",
            "correction": "memory_corrections",
            "summary": "session_summaries",
            "candidate": "memory_candidates",
            "turn": "memory_turns_v2",
        }
        table = hard_tables.get(prefix) or soft_tables.get(prefix)
        if table is None or not self.store.table_exists(table):
            return False
        if prefix != "project" and not raw_id.isdigit():
            return False
        with self.store.transaction() as conn:
            if prefix in hard_tables:
                cursor = conn.execute(f"DELETE FROM {table} WHERE id = ?", (raw_id,))
            else:
                cursor = conn.execute(
                    f"UPDATE {table} SET deleted_at = STRFTIME('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ? AND deleted_at IS NULL",
                    (raw_id,),
                )
        return cursor.rowcount == 1

    def schema_version(self) -> int:
        return self.store.schema_version


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()
