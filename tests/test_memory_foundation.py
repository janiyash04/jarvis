import sqlite3
import tempfile
from pathlib import Path
import unittest

from memory_system import CandidateDecision, MemoryKind, MemoryManager, SQLiteMemoryStore


class MemoryFoundationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "memory.db"
        self.manager = MemoryManager(SQLiteMemoryStore(self.db_path), max_turns=20)

    def tearDown(self):
        self.manager.close()
        self.temp_dir.cleanup()

    def restart(self) -> None:
        self.manager.close()
        self.manager = MemoryManager(SQLiteMemoryStore(self.db_path), max_turns=20)

    def test_additive_migrations_preserve_legacy_tables_and_rows(self):
        self.manager.close()
        connection = sqlite3.connect(self.db_path)
        connection.execute("CREATE TABLE facts(id INTEGER PRIMARY KEY, fact TEXT, created_at TEXT)")
        connection.execute("CREATE TABLE procedures(id INTEGER PRIMARY KEY, name TEXT, steps TEXT, created_at TEXT)")
        connection.execute("CREATE TABLE conversation_turns(id INTEGER PRIMARY KEY, role TEXT, text TEXT, created_at TEXT)")
        connection.execute("INSERT INTO facts VALUES (1, 'legacy preference', '2026-01-01')")
        connection.execute("INSERT INTO procedures VALUES (1, 'legacy task', 'step one', '2026-01-01')")
        connection.execute("INSERT INTO conversation_turns VALUES (1, 'user', 'legacy turn', '2026-01-01')")
        connection.commit()
        connection.close()

        self.manager = MemoryManager(SQLiteMemoryStore(self.db_path))

        self.assertEqual(self.manager.schema_version(), 2)
        self.assertEqual(self.manager.store.fetchone("SELECT COUNT(*) AS n FROM facts")["n"], 1)
        self.assertEqual(self.manager.store.fetchone("SELECT COUNT(*) AS n FROM procedures")["n"], 1)
        self.assertEqual(self.manager.store.fetchone("SELECT COUNT(*) AS n FROM conversation_turns")["n"], 1)
        identifiers = {item.identifier for item in self.manager.search("legacy")}
        self.assertEqual(identifiers, {"legacy-fact:1", "legacy-procedure:1", "legacy-turn:1"})

    def test_migrations_are_idempotent_across_restart(self):
        self.assertEqual(self.manager.schema_version(), 2)
        self.restart()
        rows = self.manager.store.fetchall("SELECT version FROM schema_migrations ORDER BY version")
        self.assertEqual([row["version"] for row in rows], [1, 2])

    def test_conversation_turns_survive_restart(self):
        self.manager.start_session("session_test")
        self.manager.log_turn("user", "continue the dashboard work")
        self.manager.log_turn("model", "I will continue it")
        self.restart()

        turns = self.manager.recent_turns()

        self.assertEqual([(turn.role, turn.text) for turn in turns[-2:]], [
            ("user", "continue the dashboard work"),
            ("model", "I will continue it"),
        ])

    def test_conversation_secrets_are_redacted_before_storage(self):
        self.manager.log_turn("user", "api_key=supersecretvalue123")

        turn = self.manager.recent_turns()[-1]

        self.assertEqual(turn.text, "[REDACTED]")
        self.assertNotIn("supersecretvalue123", turn.text)

    def test_ending_session_creates_restart_safe_summary(self):
        self.manager.start_session("session_summary")
        self.manager.log_turn("user", "finish the memory milestone")
        summary = self.manager.end_session("session_summary")
        self.restart()

        found = self.manager.view(summary.identifier)

        self.assertIsNotNone(found)
        self.assertIn("finish the memory milestone", found.content)

    def test_preference_survives_restart(self):
        self.manager.set_preference("ui", "dashboard_startup_mode", "orb")
        self.restart()

        preference = self.manager.get_preference("ui", "dashboard_startup_mode")

        self.assertEqual(preference.value, "orb")

    def test_preference_update_records_revision(self):
        first = self.manager.set_preference("ui", "dashboard_startup_mode", "minimized")
        self.manager.set_preference("ui", "dashboard_startup_mode", "full_dashboard", reason="user correction")

        row = self.manager.store.fetchone(
            "SELECT old_value, new_value, reason FROM preference_revisions WHERE preference_id = ?",
            (int(first.identifier.split(":")[1]),),
        )

        self.assertEqual((row["old_value"], row["new_value"], row["reason"]),
                         ("minimized", "full_dashboard", "user correction"))

    def test_active_project_context_survives_restart(self):
        project = self.manager.remember_project(
            "JARVIS", "Milestone 14 is active; preserve legacy memory", make_active=True
        )
        self.restart()

        active = self.manager.get_active_project()

        self.assertEqual(active.identifier, project.identifier)
        self.assertIn("preserve legacy memory", active.summary)

    def test_switching_active_project_is_exclusive(self):
        first = self.manager.remember_project("First", "first context", make_active=True)
        second = self.manager.remember_project("Second", "second context", make_active=False)

        activated = self.manager.set_active_project(second.identifier)

        self.assertEqual(activated.identifier, second.identifier)
        first_row = self.manager.store.fetchone("SELECT is_active FROM memory_projects WHERE id = ?", (first.identifier,))
        self.assertEqual(first_row["is_active"], 0)

    def test_procedure_survives_restart(self):
        procedure = self.manager.remember_procedure("study mode", "Open notes, then start a timer")
        self.restart()

        found = self.manager.view(procedure.identifier)

        self.assertEqual(found.kind, MemoryKind.PROCEDURE)
        self.assertIn("start a timer", found.content)

    def test_explicit_correction_is_searchable(self):
        correction = self.manager.record_correction("meeting time", "9 AM", "2 PM")

        found = self.manager.search("2 PM", kind="correction")

        self.assertEqual(found[0].identifier, correction.identifier)
        self.assertEqual(found[0].title, "meeting time")

    def test_secret_candidate_is_rejected_without_a_database_row(self):
        candidate = self.manager.propose_candidate(
            "fact", "password=huntertwo123", source="conversation"
        )

        row = self.manager.store.fetchone("SELECT COUNT(*) AS n FROM memory_candidates")

        self.assertIs(candidate.decision, CandidateDecision.REJECTED)
        self.assertIsNone(candidate.identifier)
        self.assertEqual(row["n"], 0)

    def test_safe_candidate_is_queued_for_review(self):
        candidate = self.manager.propose_candidate(
            "preference", "Prefer concise responses", source="conversation"
        )

        self.assertIs(candidate.decision, CandidateDecision.PENDING)
        self.assertEqual(self.manager.view(candidate.identifier).content, "Prefer concise responses")

    def test_keyword_search_spans_multiple_memory_kinds(self):
        self.manager.set_preference("general", "theme", "aurora blue")
        self.manager.remember_project("Aurora", "aurora blue dashboard", make_active=True)

        results = self.manager.search("aurora")

        self.assertEqual({item.kind for item in results}, {MemoryKind.PREFERENCE, MemoryKind.PROJECT})

    def test_view_and_exact_delete_do_not_remove_neighbors(self):
        first = self.manager.set_preference("general", "first", "one")
        second = self.manager.set_preference("general", "second", "two")

        self.assertTrue(self.manager.delete(first.identifier))

        self.assertIsNone(self.manager.view(first.identifier))
        self.assertEqual(self.manager.view(second.identifier).content, "two")
        self.assertFalse(self.manager.delete(first.identifier))

    def test_turn_limit_soft_deletes_only_old_new_turns(self):
        self.manager.close()
        self.manager = MemoryManager(SQLiteMemoryStore(self.db_path), max_turns=3)
        for index in range(5):
            self.manager.log_turn("user", f"turn {index}")

        active = self.manager.store.fetchone(
            "SELECT COUNT(*) AS n FROM memory_turns_v2 WHERE deleted_at IS NULL"
        )
        deleted = self.manager.store.fetchone(
            "SELECT COUNT(*) AS n FROM memory_turns_v2 WHERE deleted_at IS NOT NULL"
        )

        self.assertEqual(active["n"], 3)
        self.assertEqual(deleted["n"], 2)


if __name__ == "__main__":
    unittest.main()
