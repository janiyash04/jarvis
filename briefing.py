"""Daily briefing -- 2026-07-15 (COMPARISON.md Phase A #3, proactivity).

One spoken morning-briefing composed from subsystems JARVIS already has:
date/time, assignments, reminders, calendar (if Google is configured), top
headlines, and a one-line system note. Every section is independently
guarded -- a feed that fails is silently skipped, never breaking the rest.

Reached two ways:
- Locally, with NO API call: router.try_local matches "brief me", "morning
  briefing", "what's my day look like" (saves a Gemini request -- this is
  exactly the kind of deterministic composite the local tier is for).
- As a Gemini tool (get_daily_briefing), so the model can call it when the
  user asks in words the local patterns don't catch.

Output is written for the ear: short lines, no markdown, no URLs.

2026-11-14: shortened. Every list section is capped at MAX_ITEMS spoken
items (the rest become "and N more"), reminders drop their "#id" prefix,
calendar entries drop raw ISO timestamps, and only the top headlines are read.
"""

import datetime
import re

MAX_ITEMS = 2        # items spoken per list section before "and N more"
MAX_HEADLINES = 2    # news headlines read aloud


def _section(fn):
    """Run one briefing section; return '' on any failure."""
    try:
        return fn() or ""
    except Exception:
        return ""


def _spoken_list(items, cap: int = MAX_ITEMS) -> str:
    """'a, b, and 3 more' -- keep a list short enough for the ear."""
    items = [i for i in items if i]
    listed = ", ".join(items[:cap])
    more = f", and {len(items) - cap} more" if len(items) > cap else ""
    return f"{listed}{more}"


def _greeting() -> str:
    hour = datetime.datetime.now().hour
    if hour < 12:
        word = "Good morning"
    elif hour < 18:
        word = "Good afternoon"
    else:
        word = "Good evening"
    today = datetime.datetime.now().strftime("%A, %B %d")
    return f"{word}. It's {today}."

def _assignments() -> str:
    import assignments

    summary = (assignments.get_assignments_summary() or "").strip()
    if not summary or "no " in summary.lower()[:20]:
        return ""
    # 2026-07-17 (live-verified): the raw summary contains an instructional
    # placeholder line "(add a due_dates.txt file...)" that got READ ALOUD,
    # and a six-item list is too much for the ear. Drop parenthetical hint
    # lines, cap the list, summarize the rest.
    items = [
        line.strip() for line in summary.splitlines()
        if line.strip() and not line.strip().startswith("(")
    ]
    if not items:
        return ""
    return f"Due: {_spoken_list(items)}."


def _reminders() -> str:
    import reminders

    text = (reminders.list_reminders() or "").strip()
    if not text or "no " in text.lower()[:20]:
        return ""
    # "#3 at 9:00 AM: call mom" -> "9:00 AM: call mom" (IDs aren't for the ear).
    items = [re.sub(r"^#\d+\s+at\s+", "", line.strip()) for line in text.splitlines()]
    return f"Reminders: {_spoken_list(items)}."


def _event_line(line: str) -> str:
    """'Standup — 2026-11-14T09:30:00+05:30' -> 'Standup at 9:30 AM'."""
    title, _, start = line.partition(" — ")
    title = title.strip()
    start = start.strip()
    if "T" not in start:
        return title
    try:
        when = datetime.datetime.fromisoformat(start.replace("Z", "+00:00"))
    except ValueError:
        return title
    return f"{title} at {when.strftime('%I:%M %p').lstrip('0')}"


def _calendar() -> str:
    import os

    from google_services import TOKEN_FILE, get_calendar_events

    # Only include the calendar if Google was ALREADY authorized: calling
    # get_calendar_events without a token launches an interactive OAuth
    # browser flow (flow.run_local_server), which must never happen in the
    # middle of a spoken briefing.
    if not os.path.exists(TOKEN_FILE):
        return ""
    text = (get_calendar_events() or "").strip()
    low = text.lower()
    if not text or "no " in low[:20] or "error" in low[:40] or "couldn't" in low[:20]:
        return ""
    items = [_event_line(line) for line in text.splitlines() if line.strip()]
    return f"Up next: {_spoken_list(items)}."


# 2026-11-14 (live log): "Welcome back, sir" was followed by sexual-assault
# and abuse headlines. The spoken greeting is small talk -- grim crime and
# violence stories stay on the dashboard's News card, not in the greeting.
_HEAVY_NEWS = re.compile(
    r"\b(sexual|rape|raped|assault|abuse|abused|murder|murdered|killed|kills|dead|death|died|stabbing|"
    r"stabbed|shooting|shot dead|suicide|paedophile|pedophile|child abuse|terror|massacre|"
    r"sentenced|prison|jailed|charged with|allegations?|accused|abusing|guilty|convicted|drugged|"
    r"trial|rapist|grooming|trafficking|for sex|molest\w*|kidnap\w*|hostage)\b",
    re.IGNORECASE,
)


def _headlines() -> str:
    from feeds import _fetch_headlines

    titles = [t for t in (_fetch_headlines(limit=10) or []) if not _HEAVY_NEWS.search(t)]
    if not titles:
        return ""
    return "In the news: " + " ... ".join(titles[:MAX_HEADLINES]) + "."


def get_daily_briefing() -> str:
    """Gives the user their daily briefing: today's date, assignments,
    reminders, calendar events, and the top news headlines, composed as one
    short spoken summary. Call when the user asks for their briefing, their
    day, a morning rundown, or what's going on today.
    """
    parts = [_greeting()]
    for fn in (_calendar, _assignments, _reminders, _headlines):
        text = _section(fn)
        if text:
            parts.append(text)
    if len(parts) == 1:
        parts.append("Nothing scheduled. A clean slate.")
    return " ".join(parts)
