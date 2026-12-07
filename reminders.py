"""
Reminders/timers -- 2026-07-10 "combined Jarvis" pass; made PERSISTENT
2026-07-11 (blueprint Block 20).

Scheduling is still threading.Timer based (works well, no new deps), but every
reminder is now also written to jarvis_tasks.db via task_store, so reminders
SURVIVE a restart: reload_pending() runs at startup, reschedules everything
still in the future, and fires anything that came due while Jarvis was off.
The reminder number the user sees is the durable DB id, so "cancel reminder 3"
means the same thing before and after a restart.
"""

import datetime
import threading

import dashboard_bridge
import task_store

_lock = threading.Lock()
_timers = {}  # id -> threading.Timer (in-process handles for cancellation)


def _fire(rid: int, message: str) -> None:
    with _lock:
        _timers.pop(rid, None)
    task_store.mark_fired(rid)
    dashboard_bridge.show_text_stage("Reminder", "DUE NOW", message)
    try:
        import voice
        voice.speak(f"Reminder: {message}")
    except Exception as e:
        print(f"[reminders] Couldn't speak reminder ({e}): {message}")
    # 2026-10-08: also push it to your phone if the Telegram channel is set
    # up (a no-op otherwise), so reminders reach you away from the PC.
    try:
        import telegram_channel
        telegram_channel.notify(f"Reminder: {message}")
    except Exception:
        pass


def _schedule(rid: int, message: str, due: datetime.datetime) -> None:
    secs = max(0.0, (due - datetime.datetime.now()).total_seconds())
    timer = threading.Timer(secs, _fire, args=(rid, message))
    timer.daemon = True
    with _lock:
        _timers[rid] = timer
    timer.start()


def set_reminder(minutes: float, message: str) -> str:
    """Sets a spoken reminder that fires after the given number of minutes.
    When it's due, Jarvis says it out loud and shows it on the dashboard.
    Convert what the user asked for into minutes (e.g. "in an hour and a
    half" -> 90, "at 6pm" -> compute minutes from now until 6pm using the
    current time from your context line). Reminders are now saved to disk, so
    they survive a restart -- fine to set one hours or days out.

    Args:
        minutes: How many minutes from now the reminder should fire (can be
            fractional, e.g. 0.5 for 30 seconds).
        message: What to say when it fires, e.g. "take the pizza out".
    """
    if minutes <= 0:
        return "The reminder time needs to be in the future."
    due = datetime.datetime.now() + datetime.timedelta(minutes=minutes)
    rid = task_store.add(message, due)
    _schedule(rid, message, due)
    return f"Reminder #{rid} set for {due.strftime('%I:%M %p').lstrip('0')}: {message}."


def list_reminders() -> str:
    """Lists all pending reminders with their IDs and due times (read from the
    persistent store, so it's accurate even right after a restart)."""
    pend = task_store.pending()
    if not pend:
        return "No reminders are set."
    return "\n".join(
        f"#{rid} at {due.strftime('%I:%M %p').lstrip('0')}: {message}"
        for rid, message, due in pend
    )


def cancel_reminder(reminder_id: int) -> str:
    """Cancels a pending reminder by its ID (use list_reminders to find it).

    Args:
        reminder_id: The number of the reminder to cancel.
    """
    rid = int(reminder_id)
    with _lock:
        timer = _timers.pop(rid, None)
    known = any(r[0] == rid for r in task_store.pending())
    if timer is None and not known:
        return f"There's no pending reminder #{reminder_id}."
    if timer is not None:
        timer.cancel()
    task_store.remove(rid)
    return f"Cancelled reminder #{rid}."


def reload_pending() -> None:
    """Called once at startup: reschedule every reminder that hasn't fired.
    Anything already overdue (came due while Jarvis was off) is scheduled with
    a zero delay, so it fires shortly after boot rather than being silently
    lost. Never raises -- a bad store shouldn't stop Jarvis from starting."""
    try:
        pend = task_store.pending()
    except Exception as e:
        print(f"[reminders] Couldn't reload saved reminders: {e}")
        return
    for rid, message, due in pend:
        _schedule(rid, message, due)
    if pend:
        print(f"[reminders] Restored {len(pend)} saved reminder(s) from the last session.")
