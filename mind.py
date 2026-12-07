"""
The cognitive layer -- 2026-07-21 ("make it get smarter / closer to human").

This is the part that turns a fixed-intelligence model into something that
COMPOUNDS: it remembers what it did, learns from how it went, tidies its own
memory, and anticipates. Three human-brain borrows, plus proactivity:

1. EPISODIC MEMORY + LEARNING LOOP (the hippocampus). Every notable task writes
   an episode -- {goal, outcome, lesson}. On a similar future task, the
   relevant lessons are retrieved (semantically, reusing the Ollama embeddings)
   and injected into the turn's context, so JARVIS stops repeating its own
   mistakes and starts applying YOUR corrections. This is the one mechanism
   that actually makes it better on day 100 than day 1.

2. CONSOLIDATION / "SLEEP" (offline reprocessing). Periodically -- once idle,
   roughly daily -- it merges near-duplicate memories, distils recent
   conversation into a few durable facts, and prunes old episodes. Without this,
   memory only grows and everything competes equally; with it, memory stays
   findable. Runs on the LOCAL model so it costs no Gemini quota.

3. PROACTIVITY (the Stark "shall I, sir?"). Combines the workflow predictor with
   what it knows to surface ONE well-timed suggestion, rather than waiting to be
   asked.

Metacognition (knowing when it's unsure) is handled at the prompt layer -- this
module just supplies the memory those judgements draw on.

Everything is SQLite + best-effort embeddings; degrades to keyword/no-op if the
local model isn't available. Never raises into a live turn.
"""

import datetime
import json
import re
import sqlite3
from pathlib import Path

_DB = Path(__file__).parent / "jarvis_memory.db"


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(_DB)
    c.execute(
        "CREATE TABLE IF NOT EXISTS episodes ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "goal TEXT NOT NULL DEFAULT '', "
        "outcome TEXT NOT NULL DEFAULT '', "
        "lesson TEXT NOT NULL DEFAULT '', "
        "vec TEXT, "
        "created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"
    )
    c.execute("CREATE TABLE IF NOT EXISTS mind_meta (key TEXT PRIMARY KEY, value TEXT)")
    return c


# ── 1. episodic memory + learning loop ───────────────────────────────────

def record_episode(goal: str, outcome: str, lesson: str = "") -> None:
    """Records what was attempted, whether it worked, and the takeaway. Called
    after tasks (esp. failures). Never raises."""
    goal = (goal or "").strip()
    lesson = (lesson or "").strip()
    if not goal and not lesson:
        return
    vec = None
    try:
        import semantic_memory
        v = semantic_memory.embed(lesson or goal)
        vec = json.dumps(v) if v else None
    except Exception:
        vec = None
    try:
        c = _conn()
        try:
            c.execute(
                "INSERT INTO episodes (goal, outcome, lesson, vec) VALUES (?, ?, ?, ?)",
                (goal, (outcome or "").strip(), lesson, vec),
            )
            c.commit()
        finally:
            c.close()
    except Exception:
        pass


def recall_lessons(goal: str, limit: int = 3, min_score: float = 0.5) -> list:
    """Returns past LESSONS most relevant to `goal`. Semantic if embeddings are
    available, else keyword, else the most recent failures. Never raises."""
    goal = (goal or "").strip()
    if not goal:
        return []
    # semantic first
    try:
        import semantic_memory
        qv = semantic_memory.embed(goal)
        if qv:
            c = _conn()
            try:
                rows = c.execute(
                    "SELECT lesson, vec FROM episodes WHERE lesson != '' AND vec IS NOT NULL"
                ).fetchall()
            finally:
                c.close()
            scored = []
            for lesson, vec_json in rows:
                try:
                    s = semantic_memory._cosine(qv, json.loads(vec_json))
                except Exception:
                    continue
                if s >= min_score:
                    scored.append((s, lesson))
            scored.sort(reverse=True)
            if scored:
                # de-dup identical lessons, keep order
                seen, out = set(), []
                for _s, l in scored:
                    if l not in seen:
                        seen.add(l); out.append(l)
                    if len(out) >= limit:
                        break
                return out
    except Exception:
        pass
    # keyword fallback (no embeddings): scan the SIGNIFICANT words of the goal,
    # not just the first, so "how do I save in notepad" still finds "save".
    try:
        words = [w for w in re.findall(r"\w+", goal.lower()) if len(w) > 3]
        if not words:
            return []
        c = _conn()
        try:
            found = []
            for w in words[:5]:
                rows = c.execute(
                    "SELECT DISTINCT lesson FROM episodes WHERE lesson != '' AND "
                    "(goal LIKE ? OR lesson LIKE ?) ORDER BY id DESC LIMIT ?",
                    (f"%{w}%", f"%{w}%", limit),
                ).fetchall()
                for r in rows:
                    if r[0] not in found:
                        found.append(r[0])
            return found[:limit]
        finally:
            c.close()
    except Exception:
        return []


def lessons_context(prompt: str) -> str:
    """A short context fragment of relevant past lessons, to ride along on the
    turn (or '' if none). Kept tiny -- a couple of lessons, not an essay."""
    lessons = recall_lessons(prompt, limit=2)
    if not lessons:
        return ""
    return " Relevant past lessons: " + " | ".join(lessons) + "."


def remember_lesson(goal: str, lesson: str) -> str:
    """Explicitly saves a lesson learned so JARVIS applies it to similar tasks
    in future. Call when the user corrects you, teaches you how they like
    something done, or you discover a better way -- e.g. "the save button is
    actually on the left" or "always confirm before deleting in this app".

    Args:
        goal: The kind of task this lesson applies to, e.g. "saving in Notepad".
        lesson: The takeaway to apply next time, in plain words.
    """
    record_episode(goal, "lesson", lesson)
    return f"Learned it -- I'll remember that for {goal}."


# ── 2. consolidation / sleep pass ────────────────────────────────────────

def _get_meta(key: str):
    try:
        c = _conn()
        try:
            row = c.execute("SELECT value FROM mind_meta WHERE key = ?", (key,)).fetchone()
        finally:
            c.close()
        return row[0] if row else None
    except Exception:
        return None


def _set_meta(key: str, value: str) -> None:
    try:
        c = _conn()
        try:
            c.execute("INSERT OR REPLACE INTO mind_meta (key, value) VALUES (?, ?)", (key, value))
            c.commit()
        finally:
            c.close()
    except Exception:
        pass


def should_consolidate(min_hours: float = 20.0) -> bool:
    """True if it's been long enough since the last consolidation."""
    last = _get_meta("last_consolidated")
    if not last:
        return True
    try:
        prev = datetime.datetime.fromisoformat(last)
        return (datetime.datetime.now() - prev).total_seconds() >= min_hours * 3600
    except Exception:
        return True


def _dedup_facts(threshold: float = 0.93) -> int:
    """Merges near-duplicate remembered facts using their embeddings, keeping
    the earliest. Returns how many duplicates were removed. No-op without
    embeddings."""
    try:
        import semantic_memory
        conn = sqlite3.connect(_DB)
        try:
            rows = conn.execute(
                "SELECT fv.fact_id, fv.vec FROM fact_vectors fv "
                "JOIN facts f ON f.id = fv.fact_id ORDER BY fv.fact_id"
            ).fetchall()
            vecs = []
            for fid, vj in rows:
                try:
                    vecs.append((fid, json.loads(vj)))
                except Exception:
                    continue
            drop = set()
            for i in range(len(vecs)):
                if vecs[i][0] in drop:
                    continue
                for j in range(i + 1, len(vecs)):
                    if vecs[j][0] in drop:
                        continue
                    if semantic_memory._cosine(vecs[i][1], vecs[j][1]) >= threshold:
                        drop.add(vecs[j][0])  # keep earlier (i), drop later dup (j)
            for fid in drop:
                conn.execute("DELETE FROM facts WHERE id = ?", (fid,))
                conn.execute("DELETE FROM fact_vectors WHERE fact_id = ?", (fid,))
            conn.commit()
            return len(drop)
        finally:
            conn.close()
    except Exception:
        return 0


def _summarize_recent() -> int:
    """Distils recent conversation into up to 3 durable facts via the LOCAL
    model, storing any that are new. Returns how many were added. No-op without
    a local chat model."""
    try:
        import conversation_log
        turns = conversation_log.recent_turns(30)
        if len(turns) < 6:
            return 0
        transcript = "\n".join(f"{r}: {t}" for r, t in turns)
        prompt = (
            "From this recent conversation, extract up to 3 DURABLE facts about "
            "the user worth remembering long-term (preferences, projects, people, "
            "habits). One per line, plain sentences, no markdown. If nothing is "
            "worth keeping, output nothing.\n\n" + transcript
        )
        # 2026-10-25: was Ollama-only -- loading an 8B model while RAM sat at
        # 93% failed with HTTP 500 and slowed the whole PC. Groq first (free,
        # ~1s); the local model only when it's already set up AND RAM allows.
        raw = ""
        try:
            import fast_lane
            raw = fast_lane.complete(prompt, max_tokens=200) or ""
        except Exception:
            raw = ""
        if not raw:
            import router
            if not router.chat_model_ready() or _ram_percent() > 85:
                return 0
            from providers.ollama import generate_text
            raw = generate_text(prompt, timeout=40.0) or ""
        import memory
        added = 0
        for line in raw.splitlines():
            line = line.strip().lstrip("-*0123456789. )").strip()
            if len(line) > 12:
                memory.remember_fact(line)
                added += 1
                if added >= 3:
                    break
        return added
    except Exception:
        return 0


def _ram_percent() -> float:
    """Physical memory in use, % (Windows API; psutil isn't installed)."""
    try:
        import ctypes

        class _MemStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        stat = _MemStatus()
        stat.dwLength = ctypes.sizeof(_MemStatus)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
        return float(stat.dwMemoryLoad)
    except Exception:
        return 0.0


def _prune_episodes(keep: int = 500) -> None:
    try:
        c = _conn()
        try:
            c.execute(
                "DELETE FROM episodes WHERE id NOT IN "
                "(SELECT id FROM episodes ORDER BY id DESC LIMIT ?)", (keep,)
            )
            c.commit()
        finally:
            c.close()
    except Exception:
        pass


def consolidate() -> str:
    """The sleep pass: merge duplicate memories, distil recent conversation into
    durable facts, prune old episodes. Safe to call any time; cheap and local.
    """
    merged = _dedup_facts()
    added = _summarize_recent()
    _prune_episodes()
    _set_meta("last_consolidated", datetime.datetime.now().isoformat())
    bits = []
    if merged:
        bits.append(f"merged {merged} duplicate memor{'y' if merged == 1 else 'ies'}")
    if added:
        bits.append(f"kept {added} new fact{'s' if added != 1 else ''} from recent chats")
    return "Consolidated my memory" + (": " + ", ".join(bits) + "." if bits else " -- nothing new to tidy.")


def run_consolidation() -> str:
    """Reorganises JARVIS's long-term memory now -- merges duplicates and saves
    durable facts from recent conversation. Call when the user asks you to tidy,
    organise, or consolidate your memory."""
    return consolidate()


# ── 3. proactivity ───────────────────────────────────────────────────────

def proactive_suggestion(now=None) -> str:
    """Returns ONE well-timed, in-character suggestion, or '' if nothing is
    worth surfacing right now. Combines the time-of-day routine with anything
    obviously useful. Caller rate-limits + decides whether to speak it."""
    now = now or datetime.datetime.now()
    try:
        import workflow_predictor
        preds = [p for p in workflow_predictor.predictions_for_now(now)
                 if p[1] >= 0.5 and p[0] not in workflow_predictor._spoken_offers]
        if preds:
            workflow_predictor._spoken_offers.add(preds[0][0])
            what = preds[0][0].strip().rstrip(".")
            return f"Around this time you usually {what}, sir. Shall I?"
    except Exception:
        pass
    return ""
