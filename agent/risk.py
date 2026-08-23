"""Deciding, before a provider is chosen, whether a request needs hands.

This drives two things:

* **Provider selection.** An actionable request may only go to a provider
  that actually exposes tools. Routing "delete that file" to a text-only
  local model produces a confident description of an action that never
  happened -- the fabricated-success failure mode in its purest form.
* **Escalation.** Higher-risk requests justify the stronger model and
  stricter confirmation handling.

The classifier is intentionally simple and lexical. It is a *routing* hint,
not a security control: authorization still happens per-tool in the gateway,
and truthfulness is still enforced against the ledger afterwards. Being
wrong here costs a suboptimal model choice, never a false success claim.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re


class RequestKind(str, Enum):
    CONVERSATIONAL = "conversational"  # answerable from knowledge alone
    RETRIEVAL = "retrieval"            # needs to look something up
    ACTIONABLE = "actionable"          # needs to change something


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


# Verbs that imply changing the world rather than describing it.
_ACTION_VERBS = {
    "open", "close", "launch", "start", "stop", "run", "execute", "play",
    "pause", "delete", "remove", "erase", "trash", "send", "email", "mail",
    "write", "save", "create", "make", "rename", "move", "copy", "install",
    "uninstall", "download", "upload", "lock", "shutdown", "restart",
    "sleep", "type", "click", "press", "scroll", "drag", "set", "schedule",
    "remind", "cancel", "add", "remember", "forget", "show", "hide",
    "minimize", "minimise", "maximize", "enable", "disable", "turn",
    "switch", "change", "update", "clear", "mute", "unmute", "record",
    "replay", "teach", "approve", "pin", "unpin", "resize",
}

_HIGH_RISK = {
    "delete", "erase", "trash", "remove", "shutdown", "restart", "format",
    "uninstall", "wipe", "send", "email", "purchase", "buy", "pay",
    "transfer", "execute", "run", "shut", "overwrite", "reset",
}

# Multi-word forms the single-word sets cannot see ("shut down", "log off").
_HIGH_RISK_PHRASES = (
    "shut down", "log off", "sign out", "factory reset", "empty the trash",
    "empty trash", "wipe the", "get rid of",
)

_RETRIEVAL_MARKERS = {
    "search", "find", "look", "check", "read", "get", "fetch", "what",
    "when", "where", "who", "how", "which", "show", "list", "tell",
    "remind me what", "recall", "remember when",
}

_WORD = re.compile(r"[a-z']+")


@dataclass(frozen=True)
class RequestClassification:
    kind: RequestKind
    risk: RiskLevel
    reason: str = ""

    @property
    def requires_tools(self) -> bool:
        return self.kind in {RequestKind.ACTIONABLE, RequestKind.RETRIEVAL}

    @property
    def is_actionable(self) -> bool:
        return self.kind is RequestKind.ACTIONABLE


def classify(text: str) -> RequestClassification:
    """Classify a request's kind and risk from its wording."""
    if not text or not text.strip():
        return RequestClassification(
            RequestKind.CONVERSATIONAL, RiskLevel.LOW, "empty"
        )

    lowered = text.lower()
    words = set(_WORD.findall(lowered))

    risk = RiskLevel.LOW
    if words & _HIGH_RISK or any(p in lowered for p in _HIGH_RISK_PHRASES):
        risk = RiskLevel.HIGH

    if words & _ACTION_VERBS or risk is RiskLevel.HIGH:
        if risk is RiskLevel.LOW:
            risk = RiskLevel.MEDIUM
        return RequestClassification(
            RequestKind.ACTIONABLE, risk, "contains an action verb"
        )

    if words & _RETRIEVAL_MARKERS:
        return RequestClassification(
            RequestKind.RETRIEVAL, risk, "asks for information"
        )

    return RequestClassification(
        RequestKind.CONVERSATIONAL, risk, "no action or lookup implied"
    )
