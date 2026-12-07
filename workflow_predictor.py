"""
Workflow predictor -- 2026-07-21 (capability audit #2h: "it should not wait to
be told what to do ... tracks my daily workflows, notices what I do ... does it
for me when I log on").

This is the time-series half of proactivity. It mines the timestamps already
sitting in the conversation log (memory_turns_v2.created_at) for DAILY
REGULARITIES: commands the user issues at roughly the same time on the same kind
of day. "Most weekday mornings, around 9, he asks for the briefing / opens the
codebase / pulls git." It then lets JARVIS anticipate — surface the routine on
login and offer to run it — instead of waiting to be asked.

Complementary to automation/suggestions.py's HabitDetector: that finds repeated
tool-name SEQUENCES ("you did A then B then C three times"); this finds
time-of-day patterns ("you do X around now"). Different signal, no overlap.

Design notes:
- Read-only over the existing SQLite log; no new tables, no new deps.
- Timestamps are stored UTC (STRFTIME ... 'now'); converted to LOCAL time here,
  since habits live in local time.
- Purely OBSERVES and OFFERS. It never auto-executes a predicted command — the
  startup surface is one spoken line offering to run the routine, gated on
  confidence and shown once per session. Acting stays behind the normal path.
- Everything degrades to empty results on any failure; never raises.
"""

import datetime
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

_DB_PATH = Path(__file__).parent / "jarvis_memory.db"

# A command must recur on at least this many distinct days to count as a habit,
# and its typical time must land within the horizon of "now" to be predicted.
_MIN_DISTINCT_DAYS = 3
_DEFAULT_HORIZON_MIN = 90
_TIME_TOLERANCE_MIN = 75  # occurrences this close in time-of-day cluster together

_STOPWORDS = {
    "can", "you", "please", "hey", "jarvis", "could", "would", "the", "a", "an",
    "to", "for", "me", "my", "i", "do", "go", "just", "now", "up", "and",
}


# Only commands that DO something can be a routine worth offering.
_ACTION_VERBS = {
    "open", "launch", "start", "play", "check", "show", "read", "run", "pull",
    "turn", "set", "put", "brief", "briefing", "lock", "mute", "pause", "resume",
    "close", "search", "find", "remind", "email", "text", "send", "summarize",
}


def _normalize(text: str) -> str:
    """Collapses phrasings to a stable signature so 'can you open vs code please'
    and 'open vs code' group together. First few significant tokens."""
    words = re.sub(r"[^\w\s]", " ", (text or "").lower()).split()
    sig = [w for w in words if w not in _STOPWORDS]
    return " ".join(sig[:5]).strip()


def _load_events():
    """Returns [(signature, local_datetime, raw_text)] for user turns. []
    on any failure."""
    try:
        conn = sqlite3.connect(_DB_PATH)
        try:
            rows = conn.execute(
                "SELECT text, created_at FROM memory_turns_v2 "
                "WHERE role = 'user' AND deleted_at IS NULL "
                "ORDER BY created_at"
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        return []
    events = []
    for text, created in rows:
        text = (text or "").strip()
        # 2026-10-25: Telegram messages answered by the cloud while the PC was
        # off, slash commands and plain chat are not routines. JARVIS was
        # offering "Around this time you usually (via Telegram while the PC
        # was off) /wake. Shall I?" -- twice in two minutes.
        if text.startswith("(") or text.startswith("/"):
            continue
        first = next((w for w in re.sub(r"[^\w\s]", " ", text.lower()).split()
                      if w not in _STOPWORDS), "")
        if first not in _ACTION_VERBS:
            continue
        dt = _parse_utc_to_local(created)
        if dt is None:
            continue
        sig = _normalize(text)
        if len(sig) < 3:
            continue
        events.append((sig, dt, text))
    return events


def _parse_utc_to_local(value: str):
    if not value:
        return None
    try:
        s = value.strip().replace("Z", "").replace("T", " ")
        # tolerate optional fractional seconds
        fmt = "%Y-%m-%d %H:%M:%S.%f" if "." in s else "%Y-%m-%d %H:%M:%S"
        dt_utc = datetime.datetime.strptime(s, fmt).replace(tzinfo=datetime.timezone.utc)
        return dt_utc.astimezone()  # -> local tz
    except Exception:
        return None


def _minute_of_day(dt) -> int:
    return dt.hour * 60 + dt.minute


def analyze():
    """Groups user commands by signature and summarizes their timing.
    Returns {signature: {count, distinct_days, median_minute, weekday_share,
    sample}} for signatures seen on >= _MIN_DISTINCT_DAYS distinct days."""
    events = _load_events()
    by_sig = defaultdict(list)
    for sig, dt, text in events:
        by_sig[sig].append((dt, text))
    out = {}
    for sig, items in by_sig.items():
        days = {dt.date() for dt, _ in items}
        if len(days) < _MIN_DISTINCT_DAYS:
            continue
        minutes = sorted(_minute_of_day(dt) for dt, _ in items)
        median_minute = minutes[len(minutes) // 2]
        weekdays = [dt.weekday() for dt, _ in items]
        # share of occurrences that fall on weekdays (Mon-Fri)
        weekday_share = sum(1 for w in weekdays if w < 5) / len(weekdays)
        out[sig] = {
            "count": len(items),
            "distinct_days": len(days),
            "median_minute": median_minute,
            "weekday_share": weekday_share,
            "sample": items[-1][1],  # most recent phrasing
        }
    return out


def predictions_for_now(now=None, horizon_min: int = _DEFAULT_HORIZON_MIN):
    """Ranked list of (sample_text, confidence, typical_hhmm) the user is likely
    to want within `horizon_min` from `now`, based on time-of-day habit."""
    now = now or datetime.datetime.now()
    now_min = _minute_of_day(now)
    is_weekday = now.weekday() < 5
    ranked = []
    for sig, info in analyze().items():
        median = info["median_minute"]
        # due within the window ahead (or just passed within tolerance)
        delta = median - now_min
        if not (-_TIME_TOLERANCE_MIN <= delta <= horizon_min):
            continue
        # weekday/weekend consistency: don't predict a weekday-only habit on a weekend
        if is_weekday and info["weekday_share"] < 0.4:
            continue
        if not is_weekday and info["weekday_share"] > 0.8:
            continue
        confidence = min(1.0, info["distinct_days"] / 7.0)
        hhmm = f"{median // 60:02d}:{median % 60:02d}"
        ranked.append((info["sample"], round(confidence, 2), hhmm))
    ranked.sort(key=lambda r: r[1], reverse=True)
    return ranked


def _spoken_list(samples):
    samples = [s.strip().rstrip(".") for s in samples]
    if len(samples) == 1:
        return samples[0]
    if len(samples) == 2:
        return f"{samples[0]} and {samples[1]}"
    return ", ".join(samples[:-1]) + f", and {samples[-1]}"


def usual_routine_text(now=None) -> str:
    """A spoken-style description of what the user usually does around now, or
    '' if there's no confident pattern."""
    preds = [p for p in predictions_for_now(now) if p[1] >= 0.4][:4]
    if not preds:
        return ""
    return _spoken_list([p[0] for p in preds])


def what_do_i_usually_do(time_of_day: str = "") -> str:
    """Tells the user their own recurring routine as learned from history --
    what they usually ask JARVIS to do, and roughly when. Call when the user
    asks what they usually do, what their routine is, or what they normally do
    at a time of day (morning/now/etc).

    Args:
        time_of_day: Optional hint like "morning", "evening", or blank for
            "around now".
    """
    now = datetime.datetime.now()
    hint = (time_of_day or "").lower()
    if "morning" in hint:
        now = now.replace(hour=9, minute=0)
    elif "afternoon" in hint:
        now = now.replace(hour=14, minute=0)
    elif "evening" in hint or "night" in hint:
        now = now.replace(hour=20, minute=0)
    preds = [p for p in predictions_for_now(now, horizon_min=180) if p[1] >= 0.4][:5]
    if not preds:
        return ("I don't have a confident read on your routine yet -- I need to "
                "watch a few more days of your normal pattern first.")
    when = "in the morning" if "morning" in hint else ("in the evening" if ("evening" in hint or "night" in hint) else "around now")
    lead = _spoken_list([p[0] for p in preds])
    return f"Around this time {when}, you usually: {lead}."


# ── once-per-session startup offer ───────────────────────────────────────
_offered = False
_spoken_offers: set = set()  # mind.proactive_suggestion() won't repeat these


def startup_offer(speak) -> None:
    """Speaks ONE proactive line on login if there's a confident routine due
    now, offering to run it. Never runs anything itself. Once per session."""
    global _offered
    if _offered:
        return
    preds = [p for p in predictions_for_now() if p[1] >= 0.5][:3]
    if not preds:
        return
    _offered = True
    _spoken_offers.update(p[0] for p in preds)
    lead = _spoken_list([p[0] for p in preds])
    line = f"Good to see you. Around this time you usually {lead}. Shall I set that up?"
    try:
        speak(line)
    except Exception as exc:
        print(f"[workflow] couldn't speak startup offer ({exc}): {line}")
