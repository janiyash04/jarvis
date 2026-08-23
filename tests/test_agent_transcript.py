"""Mishears must cost a clarifying question, never an action.

The classifier is biased towards accepting input: a wrong "OK" only restores
the previous behaviour, whereas a wrong "LOW" is friction the user feels on
every turn. These tests pin both directions.
"""

import unittest

from agent.transcript import TranscriptConfidence, assess


class AcceptsRealRequestsTests(unittest.TestCase):
    def test_commands_are_accepted(self):
        for text in (
            "open chrome",
            "close spotify",
            "delete that file",
            "send an email to tim",
            "play some music",
            "lock the pc",
            "remind me at six",
            "type this out",
        ):
            self.assertEqual(assess(text).confidence, TranscriptConfidence.OK, text)

    def test_questions_are_accepted(self):
        for text in (
            "what time is it",
            "how cold is it outside",
            "who won the game",
            "is it going to rain",
            "why did that fail",
        ):
            self.assertEqual(assess(text).confidence, TranscriptConfidence.OK, text)

    def test_conversation_and_greetings_are_accepted(self):
        for text in (
            "hello there",
            "good morning",
            "thanks jarvis",
            "never mind",
            "go back to sleep",
        ):
            self.assertEqual(assess(text).confidence, TranscriptConfidence.OK, text)

    def test_topic_phrases_are_accepted(self):
        for text in ("the weather in london", "news about ai", "battery status"):
            self.assertEqual(assess(text).confidence, TranscriptConfidence.OK, text)

    def test_single_words_and_long_speech_are_accepted(self):
        self.assertEqual(assess("stop").confidence, TranscriptConfidence.OK)
        self.assertEqual(
            assess(
                "so the thing about the access database project is that the "
                "subform linking fields keep resetting themselves"
            ).confidence,
            TranscriptConfidence.OK,
        )


class RejectsMishearsTests(unittest.TestCase):
    def test_the_real_logged_mishear_is_flagged(self):
        # From jarvis.log 2026-08-23 17:01 -- this drove a browser navigation.
        assessment = assess("ganado taxi from fairfield ohio")
        self.assertEqual(assessment.confidence, TranscriptConfidence.LOW)
        self.assertFalse(assessment.may_act)

    def test_word_salad_is_flagged(self):
        for text in (
            "fairfield ohio cincinnati",
            "banana keyboard tuesday",
        ):
            self.assertEqual(assess(text).confidence, TranscriptConfidence.LOW, text)

    def test_empty_input_is_empty(self):
        self.assertEqual(assess("").confidence, TranscriptConfidence.EMPTY)
        self.assertEqual(assess("   ").confidence, TranscriptConfidence.EMPTY)
        self.assertEqual(assess(None).confidence, TranscriptConfidence.EMPTY)
        self.assertEqual(assess("...!?").confidence, TranscriptConfidence.EMPTY)

    def test_low_confidence_never_permits_action(self):
        self.assertFalse(assess("ganado taxi from fairfield ohio").may_act)
        self.assertTrue(assess("open chrome").may_act)


if __name__ == "__main__":
    unittest.main()
