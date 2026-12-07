"""profile/about_me.md -> prompt layer + idempotent memory seeding (2026-10-08)."""

from pathlib import Path
import sqlite3
import tempfile
import unittest

from prompts import PromptComposer
import user_profile

PROFILE = """# About me
instructions for the human, not the model

## Facts
- My name is Test.
- I like ___ things.
- I study CS.

## How I like you to work
- Be brief.
"""


class ProfileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.path = self.dir / "about_me.md"
        self.path.write_text(PROFILE, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_facts_skip_placeholders(self):
        self.assertEqual(user_profile.profile_facts(self.path), ["My name is Test.", "I study CS."])

    def test_seeding_is_idempotent(self):
        db = self.dir / "m.db"
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE facts (id INTEGER PRIMARY KEY, fact TEXT)")
        conn.execute("INSERT INTO facts (fact) VALUES ('my name is test')")
        conn.commit()
        conn.close()
        stored = []

        def remember(fact):
            stored.append(fact)
            c = sqlite3.connect(db)
            c.execute("INSERT INTO facts (fact) VALUES (?)", (fact,))
            c.commit()
            c.close()
            return f"Got it, I'll remember: {fact}"

        self.assertEqual(user_profile.seed_memory(self.path, remember, db), 1)
        self.assertEqual(stored, ["I study CS."])
        self.assertEqual(user_profile.seed_memory(self.path, remember, db), 0)

    def test_profile_is_appended_to_the_system_prompt_without_preamble(self):
        composer = PromptComposer(Path(__file__).parents[1] / "prompts", profile_path=self.path)
        prompt = composer.compose("hi")
        self.assertIn("## about_the_user", prompt)
        self.assertIn("I study CS.", prompt)
        self.assertNotIn("instructions for the human", prompt)

    def test_missing_profile_changes_nothing(self):
        composer = PromptComposer(Path(__file__).parents[1] / "prompts", profile_path=self.dir / "nope.md")
        self.assertNotIn("about_the_user", composer.compose("hi"))


if __name__ == "__main__":
    unittest.main()
