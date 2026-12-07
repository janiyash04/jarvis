"""Deterministic reconciliation of what the model *said* against what ran.

Prompts already tell JARVIS never to invent a completed action. Prompts are
advice; a model under pressure still says "Done, sir." after a tool it never
called, or after one that failed. This module removes the model's ability to
have the last word on that question.

The contract:

    A sentence may assert that a side-effecting action happened only if the
    execution ledger contains a record that proves it.

Everything else -- conversation, analysis, questions, descriptions of what
JARVIS is *about* to do -- passes through untouched. The guard works at
sentence granularity precisely so that a single unsupported claim doesn't
discard an otherwise good answer.

The guard is intentionally conservative in one direction only: when it is
unsure whether a sentence is a completion claim, it leaves it alone. It is
not a content filter and must never mangle ordinary speech.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import re

from .ledger import ActionState, ExecutionLedger, ExecutionRecord, SideEffect


class ClaimVerdict(str, Enum):
    SUPPORTED = "supported"            # a record proves it
    UNVERIFIED = "unverified"          # ran, but nothing confirmed the effect
    CONTRADICTED = "contradicted"      # a matching record failed/was denied
    UNSUPPORTED = "unsupported"        # nothing in the ledger backs this at all
    NOT_A_CLAIM = "not_a_claim"


# --- claim vocabulary -------------------------------------------------------
#
# Families group the verbs a user would hear ("opened", "launched") with the
# tools that can legitimately license them. A claim is matched to records by
# family, so "I sent the email" is not satisfied by a successful clipboard
# write that happened to run in the same turn.

_FAMILY_VERBS: dict[str, tuple[str, ...]] = {
    "open": ("opened", "launched", "started up", "brought up", "pulled up", "fired up"),
    "close": ("closed", "shut", "quit", "dismissed", "minimized", "minimised", "hid"),
    "send": ("sent", "emailed", "mailed", "replied", "forwarded", "posted", "submitted"),
    "delete": ("deleted", "removed", "trashed", "erased", "wiped", "cleared out"),
    "write": ("saved", "wrote", "written", "created", "made the file", "updated the file"),
    "schedule": ("scheduled", "set a reminder", "set the reminder", "added the event",
                 "created the event", "booked", "put it on your calendar"),
    "move": ("moved", "renamed", "copied", "relocated"),
    "input": ("typed", "clicked", "pressed", "entered it", "filled in", "filled out"),
    "media": ("played", "paused", "skipped", "muted", "unmuted"),
    "power": ("locked", "shut down", "restarted", "put it to sleep"),
    "config": ("set", "changed", "enabled", "disabled", "turned on", "turned off",
               "configured", "switched"),
    "remember": ("remembered", "noted", "saved that", "stored", "memorized", "memorised"),
    "run": ("ran", "executed", "installed"),
}

# Tool-name fragments that license each family. Matched as substrings against
# the registered tool name, so "app.open"/"open_application" both map to open.
_FAMILY_TOOL_HINTS: dict[str, tuple[str, ...]] = {
    "open": ("open", "show", "launch", "start", "camera.open", "dashboard.show"),
    "close": ("close", "dismiss", "minimize", "stop", "hide", "exit"),
    # computer.operate drives the real screen and is verified by a fresh
    # screenshot check, so it can license what it visibly did (10-30: it
    # typed and sent a message to Claude, verified, and the reply was still
    # rewritten to "I haven't actually done that yet").
    "send": ("email", "compose", "send", "mail", "post", "computer.operate"),
    "delete": ("delete", "remove", "forget", "trash"),
    "write": ("write", "save", "create", "file.write"),
    "schedule": ("remind", "schedule", "calendar", "event"),
    "move": ("move", "rename", "copy"),
    "input": ("type", "click", "press", "key", "mouse", "ui_steps", "ui.steps", "computer.operate"),
    "media": ("media", "play", "pause", "volume"),
    "power": ("lock", "sleep", "shutdown", "restart", "power"),
    "config": ("config", "setting", "ui.", "preference", "mode", "timeout", "power.set"),
    "remember": ("remember", "memory", "fact", "preference", "project", "lesson"),
    "run": ("run", "command", "execute", "script", "skill"),
}

# Outcome assertions: describing the RESULT rather than the action. "It's
# gone" means exactly what "I deleted it" means, but has no first-person verb,
# so the action-claim matcher never saw it. On 2026-09-08 a delete failed
# (the path was invented), and JARVIS said "That file's already gone, sir."
# and then "It's gone." -- twice, to a user looking at the file. Both walked
# straight past the guard. An assertion about the world after an action is a
# claim about that action and is judged the same way.
_STATE_SUBJECT = (
    r"(?:it|that|this|the (?:file|folder|window|tab|app|email|message|note|"
    r"document|event|reminder)|(?:file|folder|window|tab|app|email)'?s?)"
)
_STATE_COPULA = r"(?:'s|\s+is|\s+was|\s+has been|\s+got|\s+are)"
_STATE_ASSERTIONS: dict[str, tuple[str, ...]] = {
    "delete": ("gone", "deleted", "removed", "in the (?:recycle )?bin",
               "trashed", "erased", "cleared"),
    "close": ("closed", "shut", "minimized", "minimised", "dismissed", "hidden"),
    "open": ("open", "up", "running", "launched", "showing", "on screen"),
    "write": ("saved", "written", "created", "updated"),
    "send": ("sent", "delivered", "on its way", "in your outbox"),
    "input": ("typed", "entered", "in the box", "filled in"),
    "schedule": ("scheduled", "set", "booked", "on your calendar"),
    "move": ("moved", "renamed", "copied"),
}
_STATE_PATTERNS: list[tuple[str, re.Pattern]] = [
    (
        family,
        re.compile(
            r"\b" + _STATE_SUBJECT + _STATE_COPULA +
            r"\s+(?:all\s+|already\s+|now\s+|now all\s+)?(?:" +
            "|".join(words) + r")\b",
            re.IGNORECASE,
        ),
    )
    for family, words in _STATE_ASSERTIONS.items()
]

# 2026-10-25 (log-verified 10-12): after powercfg FAILED, the next turn said
# "Screen timeout's set to thirty minutes." -- a claim about a SETTING's
# state, whose subject ("screen timeout") the patterns above never covered.
# Any assertion that a setting now has some value is a config claim. A read
# in the same turn (the model actually looked) also licenses it -- see
# _matches -- so "volume's at 40%" after reading it still passes.
_SETTING_NOUN = (
    r"(?:(?:screen|display|monitor|sleep|power|lock ?screen)\s+)?"
    r"(?:time-?out|volume|brightness|wallpaper|theme|dark mode|light mode|wi-?fi|"
    r"bluetooth|sleep|alarm|timer|setting|settings|night light|do not disturb|"
    r"focus mode|airplane mode|resolution|screen)"
)
_SETTING_STATE = re.compile(
    r"\b" + _SETTING_NOUN + r"(?:'s|\s+is|\s+was|\s+has been|\s+are|\s+were)\s+"
    r"(?:now\s+|all\s+|already\s+)?"
    r"(?:set|changed|at|on|off|enabled|disabled|turned|switched|updated|down|up|"
    r"muted|unmuted|maxed)\b",
    re.IGNORECASE,
)
_STATE_PATTERNS.append(("config_state", _SETTING_STATE))
# 2026-11-18 (live log): asked to unlock the PC, Jarvis ran power.lock and
# replied "It's unlocked." Nothing in Jarvis can unlock Windows, so this claim
# is never supported.
_STATE_PATTERNS.append(("unlock", re.compile(r"\b(?:it'?s|it is|pc is|computer is|screen is|that'?s)\s+(?:now\s+)?unlocked\b"
                                             r"|\bi(?:'ve| have)?\s+unlocked\b", re.IGNORECASE)))

# Bare completion assertions with no verb of their own.
_BARE_DONE = re.compile(
    r"^(?:it'?s\s+|that'?s\s+|all\s+)?"
    # 2026-10-30: "ready" dropped and "all set" only without "for/to/when" --
    # a casual "Alr" got "Ready when you are." rewritten into "I haven't
    # actually done that yet." Readiness is not a completion claim.
    r"(?:done|sorted|handled|taken care of|all set(?!\s+(?:for|to|when|if))|complete|completed)\b",
    re.IGNORECASE,
)

# 2026-11-14 (live log): "Organize my PC?" -> "yes" -> "On it." with no tool
# call at all, then nothing happened. Saying work has started is a claim too.
_IN_PROGRESS = re.compile(
    r"^(?:okay,?\s+|ok,?\s+|sure,?\s+|alright,?\s+)?"
    r"(?:(?:i'?m|i am)\s+)?(?:on it|working on it|on the case|getting (?:on|started on) it|starting (?:on it|now)|"
    r"(?:turning|switching|closing|shutting|opening|minimi[sz]ing|hiding|typing|pasting|sending|scrolling)\s+(?:it|that|this|them|the\s+\w+)\b|"
    # 2026-11-22 (live log): "Researching streaming live video...", "Delegating that to
    # Claude Code now", "Still pushing through it" -- all with no tool call.
    r"(?:still\s+|now\s+)?(?:researching|delegating|handing (?:it|that|this) (?:off|over)|kicking off|pushing through|"
    r"looking into|digging into|"
    r"(?:building|fixing|writing up|searching for|checking on)\s+(?:it|that|this|the|a|an|your|my)\b)\b|"
    r"(?:i'?ve|i have)\s+started(?:\s+on)?\s+(?:it|that|this))\b",
    re.IGNORECASE,
)

# 2026-11-23 (live log): "So the new skill is in and working??" -> "Active and
# verified, sir." without checking anything. Saying something works or was
# verified needs at least one tool result behind it in this turn.
_WORKING = re.compile(
    r"\b(?:active and verified|verified and (?:active|working)|"
    r"(?:it'?s|it is|that'?s|everything'?s|everything is|all)\s+(?:now\s+)?(?:working|up and running|live and working)|"
    r"(?:it|that) works now)\b",
    re.IGNORECASE,
)

# First-person agent framing: "I opened", "I've sent", "I have deleted".
_FIRST_PERSON = re.compile(r"\bi(?:'ve|\s+have|\s+just)?\s+", re.IGNORECASE)

# Phrases that mark intent/possibility rather than completion. If one of these
# governs the sentence, it is not a completion claim.
_NON_CLAIM_MARKERS = (
    "shall i", "should i", "would you like", "do you want", "want me to",
    "i can ", "i could ", "i will ", "i'll ", "let me ", "i'm going to",
    "i am going to", "about to", "trying to", "attempting to", "if you",
    "would have", "could have", "i haven't", "i have not", "i didn't",
    "i did not", "couldn't", "could not", "unable to", "wasn't able",
    "was not able", "failed to", "?", "i wasn't", "i was not",
    # Hedges and uncertainty are not assertions. "I can't tell if it's gone"
    # must not be read as "it's gone".
    "can't tell", "cannot tell", "not sure", "unsure", "if it", "whether",
    "might be", "may be", "seems", "looks like", "i think", "i believe",
    "hopefully", "should be", "should have", "probably", "possibly",
    "can't confirm", "cannot confirm", "not certain",
)


@dataclass(frozen=True)
class Claim:
    sentence: str
    family: str
    verdict: ClaimVerdict = ClaimVerdict.NOT_A_CLAIM
    evidence: ExecutionRecord | None = None
    reason: str = ""


@dataclass
class GuardDecision:
    text: str
    original_text: str
    modified: bool = False
    claims: list[Claim] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def unsupported_claims(self) -> list[Claim]:
        return [
            claim for claim in self.claims
            if claim.verdict in {ClaimVerdict.UNSUPPORTED, ClaimVerdict.CONTRADICTED}
        ]

    def as_dict(self) -> dict[str, object]:
        return {
            "modified": self.modified,
            "notes": self.notes,
            "claims": [
                {
                    "sentence": claim.sentence,
                    "family": claim.family,
                    "verdict": claim.verdict.value,
                    "tool": claim.evidence.tool_name if claim.evidence else None,
                    "reason": claim.reason,
                }
                for claim in self.claims
            ],
        }


_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def split_sentences(text: str) -> list[str]:
    """Split into sentences, preserving the original substrings."""
    if not text:
        return []
    parts = [part.strip() for part in _SENTENCE_SPLIT.split(text.strip())]
    return [part for part in parts if part]


def claim_families(sentence: str) -> list[str]:
    """Every completion family a sentence asserts.

    A sentence counts as a completion claim when it both (a) contains a
    completion verb or a bare "done" assertion, and (b) is not governed by an
    intent/negation marker such as "shall I" or "I couldn't".

    All families are returned, not just the first: "I've opened Chrome and
    sent the email" asserts two separate things, and checking only the first
    would let a fabricated second half through on the back of a genuine
    first half.
    """
    lowered = sentence.lower().strip()
    if not lowered:
        return []

    # Questions and offers are never completion claims.
    for marker in _NON_CLAIM_MARKERS:
        if marker in lowered:
            return []

    found: list[str] = []
    if _BARE_DONE.match(lowered):
        found.append("generic")
    if _IN_PROGRESS.match(lowered):
        found.append("in_progress")
    if _WORKING.search(lowered):
        found.append("working_claim")

    # Outcome assertions ("it's gone", "the window is closed") are claims
    # about the action that would have produced that state.
    for family, pattern in _STATE_PATTERNS:
        if family not in found and pattern.search(lowered):
            found.append(family)

    for family, verbs in _FAMILY_VERBS.items():
        if family in found:
            continue
        for verb in verbs:
            # Word-boundary match so "opened" doesn't fire inside a longer
            # word, and "set" doesn't fire on "settings".
            if re.search(rf"\b{re.escape(verb)}\b", lowered):
                # Require first-person agency OR sentence-initial verb
                # ("Opened Chrome for you."). Third-party descriptions such as
                # "the installer created a folder" are not JARVIS's claims.
                if _FIRST_PERSON.search(lowered) or lowered.startswith(verb):
                    found.append(family)
                    break
    return found


def classify_sentence(sentence: str) -> str | None:
    """The primary completion family a sentence asserts, or None."""
    families = claim_families(sentence)
    return families[0] if families else None


def _family_matches_tool(family: str, tool_name: str) -> bool:
    if family == "generic":
        return True
    hints = _FAMILY_TOOL_HINTS.get(family, ())
    lowered = tool_name.lower()
    return any(hint in lowered for hint in hints)


def _matches(family: str, record: ExecutionRecord) -> bool:
    if family == "working_claim":
        return True  # any tool result this turn (a check counts)
    if family == "in_progress":
        # "On it." needs something actually started: any action or background job.
        return record.side_effect is not SideEffect.NONE
    if family == "generic":
        # A bare "Done." asserts that something was *carried out*. Reading the
        # screen or the clock is not carrying anything out, so a read must
        # never license it -- otherwise a turn that only looked at a web page
        # could support "Done." for an action that was denied.
        return record.side_effect is not SideEffect.NONE
    if family == "config_state":
        # A setting's value may be asserted after changing it OR after
        # reading it; it may not be asserted out of thin air.
        return True
    return _family_matches_tool(family, record.tool_name)


def _best_record(
    family: str, records: tuple[ExecutionRecord, ...]
) -> ExecutionRecord | None:
    matches = [r for r in records if _matches(family, r)]
    return matches[-1] if matches else None


def evaluate_claim(family: str, ledger: ExecutionLedger) -> Claim:
    """Judge one completion family against the ledger."""
    proven = ledger.completed_actions()
    unverified = ledger.unverified_actions()
    unsuccessful = ledger.unsuccessful_actions()

    record = _best_record(family, proven)
    if record is not None:
        return Claim("", family, ClaimVerdict.SUPPORTED, record,
                     "verified execution record")

    record = _best_record(family, unsuccessful)
    if record is not None:
        return Claim("", family, ClaimVerdict.CONTRADICTED, record,
                     f"matching execution ended {record.state.value}")

    record = _best_record(family, unverified)
    if record is not None:
        return Claim("", family, ClaimVerdict.UNVERIFIED, record,
                     "executed but the effect was not independently confirmed")

    return Claim("", family, ClaimVerdict.UNSUPPORTED, None,
                 "no execution record for this action in this turn")


def _honest_replacement(claim: Claim) -> str:
    """Ledger-derived language for a claim the evidence doesn't support."""
    record = claim.evidence
    if claim.verdict is ClaimVerdict.UNVERIFIED and record is not None:
        target = _describe_target(record)
        return (
            f"I ran that{target}, but I couldn't confirm it actually took effect."
        )
    if claim.verdict is ClaimVerdict.CONTRADICTED and record is not None:
        target = _describe_target(record)
        if record.state is ActionState.DENIED:
            return f"I wasn't permitted to do that{target}."
        if record.state is ActionState.TIMED_OUT:
            return f"That{target} timed out before it finished."
        if record.state is ActionState.CANCELLED:
            return f"That{target} was cancelled before it completed."
        detail = record.message.strip() if record.message else ""
        if detail and len(detail) < 120:
            return f"That didn't work{target}: {detail}"
        return f"That didn't work{target}."
    if claim.family == "config_state":
        return "I haven't actually checked or changed that setting yet."
    if claim.family == "in_progress":
        return "I haven't started on that yet."
    if claim.family == "working_claim":
        return "I haven't actually checked that yet."
    if claim.family == "unlock":
        return "I can't unlock the PC -- Windows needs your PIN or password at the keyboard."
    return "I haven't actually done that yet."


_FAMILY_PAST_TENSE = {
    "open": "opened", "close": "closed", "send": "sent", "delete": "deleted",
    "write": "saved", "schedule": "scheduled", "move": "moved",
    "input": "entered that", "media": "done that", "power": "done that",
    "config": "changed that", "remember": "remembered that", "run": "ran that",
    "generic": "done that", "config_state": "changed that", "in_progress": "started that", "working_claim": "checked that",
}


def _completed_fragment(claim: Claim) -> str:
    """Ledger-derived wording for the part that genuinely did happen."""
    verb = _FAMILY_PAST_TENSE.get(claim.family, "done that")
    target = ""
    if claim.evidence is not None:
        target = _describe_target(claim.evidence).replace(" on ", " ", 1).strip()
    return f"I {verb} {target}".strip() if target else f"I {verb}"


def _partial_replacement(supported: list[Claim], offending: Claim) -> str:
    """Report a mixed sentence honestly instead of discarding the true half.

    "I've opened Chrome and sent the email" where only the first happened
    must not collapse to a bare failure -- the user needs to know Chrome
    really is open.
    """
    failure = _honest_replacement(offending)
    if not supported:
        return failure
    done = _completed_fragment(supported[0])
    return f"{done}, but {failure[0].lower()}{failure[1:]}"


def _describe_target(record: ExecutionRecord) -> str:
    """A short ' (on X)' fragment naming what the tool acted on, if obvious."""
    for key in ("app_name", "path", "url", "target", "name", "query"):
        value = record.arguments.get(key)
        if isinstance(value, str) and value.strip() and len(value) < 80:
            return f" on {value.strip()}"
    return ""


def enforce(
    text: str,
    ledger: ExecutionLedger,
    *,
    allow_rewrite: bool = True,
) -> GuardDecision:
    """Reconcile ``text`` against ``ledger``; rewrite unsupported claims.

    Returns a decision carrying the (possibly corrected) text plus the full
    reasoning, so callers can log exactly why a sentence was changed.
    """
    decision = GuardDecision(text=text, original_text=text)
    if not text or not text.strip():
        return decision

    sentences = split_sentences(text)
    if not sentences:
        return decision

    rebuilt: list[str] = []
    changed = False

    for sentence in sentences:
        families = claim_families(sentence)
        if not families:
            rebuilt.append(sentence)
            continue

        # A sentence may assert several things. It survives only if every
        # claim in it is supported; the first unsupported one governs the
        # correction.
        offending: Claim | None = None
        supported: list[Claim] = []
        for family in families:
            verdict = evaluate_claim(family, ledger)
            claim = Claim(
                sentence=sentence,
                family=family,
                verdict=verdict.verdict,
                evidence=verdict.evidence,
                reason=verdict.reason,
            )
            decision.claims.append(claim)
            if claim.verdict is ClaimVerdict.SUPPORTED:
                supported.append(claim)
            elif offending is None:
                offending = claim

        if offending is None or not allow_rewrite:
            rebuilt.append(sentence)
            continue

        rebuilt.append(_partial_replacement(supported, offending))
        changed = True
        decision.notes.append(
            f"Replaced unsupported '{offending.family}' claim "
            f"({offending.verdict.value}): {offending.reason}"
        )

    if changed:
        decision.text = " ".join(rebuilt).strip()
        decision.modified = True
    return decision


def render_action_summary(ledger: ExecutionLedger) -> str:
    """Build truthful action language directly from the ledger.

    Used when the model produced no usable text (for example it emitted only
    function-call parts), so the user still hears an accurate account rather
    than a generic "I'm not sure how to respond to that."
    """
    records = ledger.side_effecting()
    if not records:
        return ""

    done = [r for r in records if r.proves_completion]
    unverified = [
        r for r in records
        if r.state is ActionState.SUCCEEDED_UNVERIFIED and not r.proves_completion
    ]
    failed = [r for r in records if r.state.is_unsuccessful]

    fragments: list[str] = []
    if done:
        names = _humanize(r.tool_name for r in done)
        fragments.append(f"Done: {names}.")
    if unverified:
        names = _humanize(r.tool_name for r in unverified)
        fragments.append(f"I ran {names} but couldn't confirm the result.")
    if failed:
        # Spoken aloud, so these must read as speech rather than as a log
        # line. Production said: "web show on https://www.google.com/search
        # ?q=Alabama+weather failed: web.show raised RuntimeError." -- a tool
        # id, a raw URL and an exception class, read out through the
        # speakers. The gateway now supplies plain wording in `message`; this
        # uses it and never re-states the tool id or a full URL.
        seen: set[str] = set()
        for record in failed[:2]:
            if record.state is ActionState.DENIED:
                line = "I wasn't allowed to do that."
            elif record.state is ActionState.TIMED_OUT:
                line = "That took too long, so I stopped."
            elif record.state is ActionState.CANCELLED:
                line = "That was cancelled."
            else:
                line = (record.message or "").strip()
                if not line or _looks_technical(line):
                    line = "That didn't go through."
                elif not _reads_as_failure(line):
                    # A bare fragment ("not authenticated") states a cause but
                    # never says the action failed. Spoken on its own it can be
                    # heard as a remark rather than a failure.
                    line = f"That didn't go through: {line[0].lower()}{line[1:]}"
            if line not in seen:
                seen.add(line)
                fragments.append(line)
    return " ".join(fragments).strip()


# Dotted forms that are ordinary English rather than tool ids.
_PROSE_DOTTED = {"e.g", "i.e", "etc.al", "vs.the"}

_TECHNICAL_MARKERS = (
    "raised", "traceback", "exception", "http://", "https://", "error:",
    "errno", "none type", "nonetype", "0x",
)


# Wording that already tells the user something went wrong.
_FAILURE_PHRASING = (
    "couldn't", "could not", "didn't", "did not", "wasn't", "was not",
    "failed", "unable", "cancelled", "canceled", "denied", "not allowed",
    "too long", "timed out", "no browser", "refused", "isn't", "is not",
)


def _reads_as_failure(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _FAILURE_PHRASING)


def _looks_technical(text: str) -> bool:
    """Whether a message reads like a log line rather than speech."""
    lowered = text.lower()
    if any(marker in lowered for marker in _TECHNICAL_MARKERS):
        return True
    # A dotted tool id such as 'web.show' or 'ui.run_steps' anywhere in the
    # sentence. The earlier version only caught one at the very start, so
    # "ui.run_steps rejected those arguments" reached the speakers intact.
    # Excludes ordinary prose like "e.g." and sentence-ending abbreviations.
    for match in re.finditer(r"\b([a-z_]{2,})\.([a-z_]{2,})\b", lowered):
        if match.group(0) not in _PROSE_DOTTED:
            return True
    return False


def _pretty(tool_name: str) -> str:
    return tool_name.replace("_", " ").replace(".", " ")


def _humanize(names) -> str:
    unique: list[str] = []
    for name in names:
        pretty = _pretty(name)
        if pretty not in unique:
            unique.append(pretty)
    if len(unique) == 1:
        return unique[0]
    if len(unique) == 2:
        return f"{unique[0]} and {unique[1]}"
    return ", ".join(unique[:-1]) + f", and {unique[-1]}"
