"""Deciding whether a transcript is a request at all.

Speech-to-text has no useful confidence signal on the free Google endpoint
this project uses, so a mangled utterance arrives looking exactly like a
clean one. The consequence is visible in the project's own logs: the
transcript "ganado taxi from fairfield ohio" was treated as an instruction
and produced a browser navigation the user never asked for, followed by
"i didn't ask for taxi get rid of that shit".

The rule implemented here is narrow on purpose:

    A transcript that does not read like a request may still be answered
    conversationally, but it must never drive a side-effecting tool.

That way a misheard phrase costs a clarifying question, never an action.
Ordinary short commands ("stop", "open chrome", "what time is it") must
keep working, so the classifier is deliberately biased towards accepting
input; it only flags utterances with no verb, no question, no pronoun and
no recognizable topic.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re


class TranscriptConfidence(str, Enum):
    OK = "ok"                  # reads like a request
    LOW = "low"                # incoherent; do not act on it
    EMPTY = "empty"


# Verbs that make an utterance an instruction. Kept broad; a false "OK" only
# returns us to previous behaviour, while a false "LOW" is user-visible
# friction, so the list errs towards inclusion.
_COMMAND_VERBS = {
    "open", "close", "start", "stop", "run", "launch", "play", "pause",
    "show", "hide", "minimize", "minimise", "maximize", "read", "write",
    "save", "delete", "remove", "send", "email", "mail", "call", "search",
    "find", "look", "check", "tell", "give", "make", "create", "set",
    "remind", "schedule", "add", "put", "move", "copy", "rename", "type",
    "click", "press", "scroll", "lock", "sleep", "shutdown", "restart",
    "remember", "forget", "recall", "explain", "compare", "summarize",
    "summarise", "translate", "calculate", "convert", "help", "go", "get",
    "turn", "switch", "change", "update", "install", "download", "upload",
    "take", "bring", "pull", "push", "quit", "exit", "wake", "listen",
    "watch", "record", "replay", "teach", "learn", "research", "browse",
    "answer", "repeat", "continue", "cancel", "undo", "clear", "mute",
    "unmute", "increase", "decrease", "raise", "lower", "dim", "brighten",
    "is", "are", "was", "were", "do", "does", "did", "can", "could",
    "will", "would", "should", "have", "has", "had", "am",
}

_QUESTION_WORDS = {
    "what", "who", "when", "where", "why", "how", "which", "whose", "whom",
}

_PRONOUNS = {
    "i", "me", "my", "mine", "you", "your", "yours", "we", "us", "our",
    "it", "its", "that", "this", "they", "them", "their", "he", "she",
    "him", "her", "jarvis",
}

# Recognizable topics that make a verbless phrase a sensible request
# ("the weather in London", "news about AI").
_TOPIC_NOUNS = {
    "weather", "time", "date", "day", "news", "email", "emails", "mail",
    "calendar", "schedule", "meeting", "meetings", "reminder", "reminders",
    "music", "song", "volume", "battery", "memory", "cpu", "disk",
    "assignment", "assignments", "homework", "class", "classes",
    "dashboard", "camera", "screen", "clipboard", "temperature",
    "forecast", "stock", "stocks", "price", "status", "briefing",
}

# Social/greeting and acknowledgement words. These are deliberate utterances,
# not mishears, and must not be met with "sorry, I didn't catch that".
_SOCIAL = {
    "hello", "hi", "hey", "morning", "afternoon", "evening", "night",
    "thanks", "thank", "cheers", "please", "sorry", "yes", "yeah", "yep",
    "no", "nope", "okay", "ok", "sure", "right", "good", "great", "nice",
    "wait", "never", "mind", "nevermind", "again", "sleep", "goodbye", "bye",
}

_WORD = re.compile(r"[a-z0-9']+")


@dataclass(frozen=True)
class TranscriptAssessment:
    text: str
    confidence: TranscriptConfidence
    reason: str = ""

    @property
    def may_act(self) -> bool:
        """Whether this transcript is allowed to drive side-effecting tools."""
        return self.confidence is TranscriptConfidence.OK

    def clarification(self) -> str:
        return "Sorry, I didn't catch that — could you say it again?"


def assess(text: str) -> TranscriptAssessment:
    """Judge whether a transcript reads like an actual request."""
    if text is None:
        return TranscriptAssessment("", TranscriptConfidence.EMPTY, "no text")

    stripped = text.strip()
    if not stripped:
        return TranscriptAssessment(stripped, TranscriptConfidence.EMPTY, "no text")

    words = _WORD.findall(stripped.lower())
    if not words:
        return TranscriptAssessment(
            stripped, TranscriptConfidence.EMPTY, "no recognizable words"
        )

    # A long utterance is almost never a mishear artefact; accept it and let
    # the normal pipeline (and the truthfulness guard) handle the rest.
    if len(words) > 8:
        return TranscriptAssessment(stripped, TranscriptConfidence.OK, "long utterance")

    # Single words are usually deliberate ("stop", "yes", "time").
    if len(words) == 1:
        return TranscriptAssessment(stripped, TranscriptConfidence.OK, "single word")

    if "?" in stripped:
        return TranscriptAssessment(stripped, TranscriptConfidence.OK, "question")

    word_set = set(words)
    if word_set & _COMMAND_VERBS:
        return TranscriptAssessment(stripped, TranscriptConfidence.OK, "has a verb")
    if word_set & _QUESTION_WORDS:
        return TranscriptAssessment(stripped, TranscriptConfidence.OK, "question word")
    if word_set & _PRONOUNS:
        return TranscriptAssessment(stripped, TranscriptConfidence.OK, "addressed")
    if word_set & _TOPIC_NOUNS:
        return TranscriptAssessment(stripped, TranscriptConfidence.OK, "known topic")
    if word_set & _SOCIAL:
        return TranscriptAssessment(stripped, TranscriptConfidence.OK, "social")

    return TranscriptAssessment(
        stripped,
        TranscriptConfidence.LOW,
        "no verb, question, pronoun or known topic — likely a mishear",
    )
