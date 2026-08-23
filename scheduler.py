"""Time-scheduled routine execution -- 2026-07-15 (the slot Milestone 16
explicitly left open: "schedule execution ... remains later work").

Runs taught automation routines at spoken times ("every weekday at 9 am,
run my morning setup") through the EXACT same playback path as a manual
run -- permissions, verification, and confirmations all still apply. The
safety property that matters: voice.confirm() declines on silence, so a
scheduled routine that reaches a destructive step while you're away simply
skips it and says so, rather than doing it unattended.

Storage is a small table in the existing jarvis_tasks.db (same restart-safe
pattern as persistent reminders). The scheduler thread wakes twice a minute;
each schedule fires at most once per day. Missed times (PC off/asleep) are
NOT fired late by design -- a 9 am routine at 3 pm is usually wrong; the
first-wake briefing covers the morning case.
"""

import datetime
import sqlite3
import threading
from pathlib import Path

_DB_PATH = Path(__file__).with_name("jarvis_tasks.db")
_lock = threading.Lock()
_started = False
_speak = None  # set by start_scheduler; falls back to print

_DAY_SETS = {
    "daily": {0, 1, 2, 3, 4, 5, 6},
    "weekdays": {0, 1, 2, 3, 4},
    "weekends": {5, 6},
    "monday": {0}, "tuesday": {1}, "wednesday": {2}, "thursday": {3},
    "friday": {4}, "saturday": {5}, "sunday": {6},
}


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_DB_PATH, timeout=5)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS routine_schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            routine TEXT NOT NULL,
            time_hhmm TEXT NOT NULL,
            days TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            last_run_date TEXT NOT NULL DEFAULT ''
        )"""
    )
    return conn


def _parse_time(text: str) -> str | None:
    """Accepts '7:30 pm', '19:30', '7 pm', '9am' -> 'HH:MM' 24h, else None."""
    t = text.strip().lower().replace(".", "")
    meridiem = None
    for suffix in ("am", "pm"):
        if t.endswith(suffix):
            meridiem = suffix
            t = t[: -len(suffix)].strip()
    if ":" in t:
        parts = t.split(":", 1)
    else:
        parts = [t, "0"]
    try:
        hour, minute = int(parts[0]), int(parts[1])
    except ValueError:
        return None
    if meridiem == "pm" and hour != 12:
        hour += 12
    if meridiem == "am" and hour == 12:
        hour = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return f"{hour:02d}:{minute:02d}"


def schedule_routine(routine_name: str, time_of_day: str, days: str = "daily") -> str:
    """Schedules an approved taught routine to run automatically at a time of
    day. Call when the user asks to run a routine on a schedule -- "every
    morning at 7 run X", "schedule my cleanup for sundays at 6 pm".

    Args:
        routine_name: The taught routine's name (see list_taught_routines).
        time_of_day: When to run it, e.g. "7:30 am", "19:00", "9 pm".
        days: "daily", "weekdays", "weekends", or a weekday name like "sunday".
    """
    hhmm = _parse_time(time_of_day)
    if hhmm is None:
        return f"I couldn't read '{time_of_day}' as a time. Try something like 7:30 am or 19:30."
    day_key = days.strip().lower()
    if day_key not in _DAY_SETS:
        return "Days should be daily, weekdays, weekends, or a weekday name like sunday."
    with _lock, _connect() as conn:
        cursor = conn.execute(
            "INSERT INTO routine_schedules (routine, time_hhmm, days) VALUES (?, ?, ?)",
            (routine_name.strip(), hhmm, day_key),
        )
    return (
        f"Scheduled '{routine_name}' for {hhmm} ({day_key}), schedule number "
        f"{cursor.lastrowid}. Destructive steps will still ask first and are "
        "skipped if nobody answers."
    )


def list_scheduled_routines() -> str:
    """Lists every scheduled routine with its id, time, and days."""
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT id, routine, time_hhmm, days, enabled FROM routine_schedules ORDER BY time_hhmm"
        ).fetchall()
    if not rows:
        return "Nothing is scheduled."
    lines = [
        f"{rid}: {name} at {hhmm} ({days})" + ("" if enabled else " [disabled]")
        for rid, name, hhmm, days, enabled in rows
    ]
    return "Scheduled routines: " + "; ".join(lines)


def cancel_scheduled_routine(schedule_id: int) -> str:
    """Cancels one scheduled routine by its schedule number.

    Args:
        schedule_id: The number shown by list_scheduled_routines.
    """
    with _lock, _connect() as conn:
        cursor = conn.execute("DELETE FROM routine_schedules WHERE id = ?", (int(schedule_id),))
    return "Cancelled." if cursor.rowcount else f"No schedule number {schedule_id}."


def _due_now(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    now = datetime.datetime.now()
    today = now.date().isoformat()
    hhmm = now.strftime("%H:%M")
    due = []
    for rid, routine, t, days, enabled, last in conn.execute(
        "SELECT id, routine, time_hhmm, days, enabled, last_run_date FROM routine_schedules"
    ):
        if enabled and t == hhmm and last != today and now.weekday() in _DAY_SETS.get(days, set()):
            due.append((rid, routine))
    return due


def _tick() -> None:
    with _lock, _connect() as conn:
        due = _due_now(conn)
        today = datetime.date.today().isoformat()
        for rid, _routine in due:
            # Stamp BEFORE running so a crash mid-routine can't cause a rerun loop.
            conn.execute("UPDATE routine_schedules SET last_run_date = ? WHERE id = ?", (today, rid))
    for _rid, routine in due:
        try:
            from automation_tools import run_taught_routine

            message = run_taught_routine(routine)
        except Exception as exc:
            message = f"Scheduled routine '{routine}' failed to start: {exc}"
        try:
            import dashboard_bridge

            dashboard_bridge.push_panel("Scheduled routine", f"{routine}: {message}")
        except Exception:
            pass
        announce = _speak or print
        try:
            announce(f"Scheduled routine {routine}: {message}")
        except Exception:
            print(f"[scheduler] {routine}: {message}")


def start_scheduler(speak=None) -> None:
    """Starts the scheduler thread (idempotent). `speak(text)` announces runs."""
    global _started, _speak
    if speak is not None:
        _speak = speak
    if _started:
        return
    _started = True

    def _loop() -> None:
        import time

        while True:
            try:
                _tick()
            except Exception as exc:
                print(f"[scheduler] tick failed: {exc}")
            time.sleep(30)

    threading.Thread(target=_loop, daemon=True).start()
