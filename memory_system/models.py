"""Typed records used by the persistent memory subsystem."""

from dataclasses import dataclass
from enum import Enum


class MemoryKind(str, Enum):
    CONVERSATION = "conversation"
    SESSION_SUMMARY = "session_summary"
    PREFERENCE = "preference"
    PROJECT = "project"
    PROCEDURE = "procedure"
    CORRECTION = "correction"
    CANDIDATE = "candidate"
    FACT = "fact"


class CandidateDecision(str, Enum):
    PENDING = "pending"
    REJECTED = "rejected"
    PROMOTED = "promoted"


@dataclass(frozen=True)
class ConversationTurn:
    identifier: str
    session_id: str | None
    role: str
    text: str
    created_at: str


@dataclass(frozen=True)
class SessionSummary:
    identifier: str
    session_id: str
    summary: str
    created_at: str


@dataclass(frozen=True)
class Preference:
    identifier: str
    namespace: str
    key: str
    value: str
    source: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class ProjectMemory:
    identifier: str
    name: str
    summary: str
    status: str
    is_active: bool
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class ProcedureMemory:
    identifier: str
    name: str
    steps: str
    source: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class Correction:
    identifier: str
    subject: str
    previous_value: str
    corrected_value: str
    source: str
    created_at: str


@dataclass(frozen=True)
class MemoryCandidate:
    identifier: str | None
    kind: str
    content: str
    source: str
    decision: CandidateDecision
    reason: str
    created_at: str | None = None


@dataclass(frozen=True)
class MemoryItem:
    identifier: str
    kind: MemoryKind
    title: str
    content: str
    source: str
    created_at: str
