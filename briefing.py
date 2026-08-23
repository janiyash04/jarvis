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
"""

import datetime


def _section(fn):
    """Run one briefing section; return '' on any failure."""
    try:
        return fn() or ""
    except Exception:
        return ""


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
    # lines, cap at three items, summarize the rest.
    items = [
        line.strip() for line in summary.splitlines()
        if line.strip() and not line.strip().startswith("(")
    ]
    if not items:
        return ""
    listed = ", ".join(items[:3])
    more = f", and {len(items) - 3} more" if len(items) > 3 else ""
    return f"On the assignment front: {listed}{more}."


def _reminders() -> str:
    import reminders

    text = (reminders.list_reminders() or "").strip()
    if not text or "no " in text.lower()[:20]:
        return ""
    return f"Reminders: {text}"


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
    if not text or "no " in text.lower()[:20] or "error" in text.lower()[:40]:
        return ""
    return f"Calendar: {text}"


def _headlines() -> str:
    from feeds import _fetch_headlines

    titles = _fetch_headlines(limit=3)
    if not titles:
        return ""
    return "In the news: " + " ... ".join(titles) + "."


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
        parts.append("Nothing on the calendar, no reminders pending, and the news feed is quiet. A clean slate.")
    return " ".join(parts)
