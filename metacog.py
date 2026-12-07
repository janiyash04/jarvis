"""Turn-level metacognition -- JARVIS watching its own performance.
2026-10-08 ("can we add the entire metacognition part to work effectively").

What already existed: prompt-level self-awareness (identity.md "Know what you
know"), the truthfulness guard, mind.py's lessons, and the critic. What was
missing is a MONITOR: nothing noticed, turn by turn, that JARVIS had just run
out of steps, hit a failing tool, or been corrected by the guard -- so the next
turn would happily try the same thing again, and "how have you been doing?"
had no honest answer.

This module, with no extra model calls (it costs nothing):

1. observe_turn(prompt, result) -- after every grounded turn, classifies it
   (clean / struggled) from the execution ledger and trace. A struggle is
   written to mind.py as an episode WITH a concrete lesson, so the existing
   lesson recall brings it back next time a similar request comes in.
2. context_note() -- for ~10 minutes after a struggle, a one-line
   self-monitoring note rides along in the next turn's context: "your last
   turn ran out of steps opening X; don't repeat the same approach".
3. self_assessment() -- a tool: an honest summary of recent performance
   (turns watched, struggles, the tools that keep failing, latest lessons,
   computer-use runs).

Computer use has its own, deeper metacognition inside computer_use.py (plan,
per-step confidence, effect detection, supervisor checkpoints).
"""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field
import threading
import time

_NOTE_TTL = 10 * 60
_FAILED_STATES = {"failed", "timed_out", "cancelled", "denied", "partial", "unknown"}


@dataclass
class TurnReview:
    at: float
    prompt: str
    struggled: bool
    reasons: list[str] = field(default_factory=list)
    failed_tools: list[str] = field(default_factory=list)
    lesson: str = ""


_lock = threading.Lock()
_history: deque[TurnReview] = deque(maxlen=200)


def _state(record) -> str:
    state = getattr(record, "state", "")
    return str(getattr(state, "value", state) or "").lower()


def review(prompt: str, result) -> TurnReview:
    """Classify one finished turn. Pure: no I/O, easy to test."""
    trace = getattr(result, "trace", None)
    loop = getattr(result, "loop", None)
    ledger = getattr(result, "ledger", None)
    stopped = str(getattr(trace, "stopped_because", "") or getattr(loop, "stopped_because", "") or "")
    reasons: list[str] = []
    failed: list[str] = []
    details: list[str] = []

    for record in (ledger.records() if ledger is not None and hasattr(ledger, "records") else ()):
        state = _state(record)
        if state in _FAILED_STATES:
            name = str(getattr(record, "tool_name", "?"))
            failed.append(name)
            msg = str(getattr(record, "message", "") or getattr(record, "error_details", "") or "")[:140]
            details.append(f"{name} {state}" + (f" ({msg})" if msg else ""))

    if stopped == "max_iterations":
        reasons.append("ran out of steps")
    if stopped.startswith("provider_error"):
        reasons.append("couldn't reach the model")
    if failed:
        reasons.append("tool trouble: " + "; ".join(details[:3]))
    if bool(getattr(result, "modified_by_guard", False)):
        reasons.append("my reply claimed more than I could verify and was corrected")

    struggled = bool(reasons) and not stopped.startswith("provider_error")
    lesson = ""
    if struggled:
        parts = []
        if "ran out of steps" in reasons:
            parts.append("I ran out of steps -- next time plan first, use fewer tool calls, "
                         "or hand multi-step screen work to computer.operate")
        if failed:
            common = Counter(failed).most_common(1)[0][0]
            parts.append(f"{common} failed here ({details[0]}); try a different tool or approach instead of repeating it")
        if any("corrected" in r for r in reasons):
            parts.append("only claim what the tool results actually confirm")
        lesson = "; ".join(parts)
    return TurnReview(time.time(), (prompt or "")[:200], struggled, reasons, failed, lesson)


def observe_turn(prompt: str, result) -> TurnReview | None:
    """Review a turn, remember it, and file a lesson if it went badly. Never raises."""
    try:
        verdict = review(prompt, result)
    except Exception as exc:
        print(f"[metacog] review failed: {exc}")
        return None
    with _lock:
        _history.append(verdict)
    if verdict.struggled:
        print(f"[metacog] struggled: {'; '.join(verdict.reasons)[:200]}")
        try:
            import mind
            mind.record_episode(verdict.prompt, "struggled: " + "; ".join(verdict.reasons)[:300], verdict.lesson)
        except Exception:
            pass
    return verdict


def context_note(now: float | None = None) -> str:
    """One self-monitoring line for the next turn, if the last one struggled recently."""
    now = time.time() if now is None else now
    with _lock:
        last = _history[-1] if _history else None
    if last is None or not last.struggled or now - last.at > _NOTE_TTL:
        return ""
    return (
        f" Self-monitor: your previous turn ('{last.prompt[:60]}') went badly -- "
        f"{'; '.join(last.reasons)[:200]}. Don't repeat the same approach; "
        "if unsure, say so and ask one question."
    )


def _recent_episodes(hours: float = 24.0, limit: int = 200) -> list[tuple[str, str, str]]:
    try:
        import mind
        c = mind._conn()
        try:
            return c.execute(
                "SELECT goal, outcome, lesson FROM episodes "
                "WHERE created_at >= datetime('now', ?) ORDER BY id DESC LIMIT ?",
                (f"-{int(hours)} hours", limit),
            ).fetchall()
        finally:
            c.close()
    except Exception:
        return []


def self_assessment() -> str:
    """Honest summary of how JARVIS has been doing lately: how many requests
    went smoothly vs. struggled, which tools keep failing, what it learned,
    and how computer-use runs went. Call when the user asks how you're doing,
    what's been going wrong, or to reflect on your performance."""
    with _lock:
        turns = list(_history)
    lines = []
    if turns:
        bad = [t for t in turns if t.struggled]
        lines.append(f"Since I started, {len(turns)} requests: {len(turns) - len(bad)} smooth, {len(bad)} rough.")
        tools = Counter(name for t in bad for name in t.failed_tools)
        if tools:
            lines.append("Tools giving me trouble: " + ", ".join(f"{n} ({c}x)" for n, c in tools.most_common(3)) + ".")
        if any("ran out of steps" in r for t in bad for r in t.reasons):
            lines.append("I've been running out of steps on longer tasks.")
    else:
        lines.append("I haven't handled any requests since I started.")

    episodes = _recent_episodes()
    cu = [e for e in episodes if e[0].startswith("computer use:")]
    if cu:
        done = sum(1 for e in cu if e[1].startswith("completed"))
        lines.append(f"Computer use in the last day: {len(cu)} runs, {done} finished.")
    lessons = [e[2] for e in episodes if e[2]][:3]
    if lessons:
        lines.append("Most recent lessons: " + " | ".join(l[:140] for l in lessons))
    return " ".join(lines)
