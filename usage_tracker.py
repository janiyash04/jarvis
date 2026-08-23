"""
Tracks Gemini API token/request usage so Jarvis can answer "how many tasks
can you still do" or "check my usage" -- 2026-07-10 addition.

Logs each request's actual token counts, pulled straight off Gemini's own
response.usage_metadata (not estimated), to a small SQLite table. Combines
that real history with the rate-limit numbers in config.py to estimate
remaining capacity. There is no public "how much quota is left" endpoint on
Google's side, so the limits themselves are just numbers you enter in
config.py for your tier -- the estimate is only as accurate as those.
"""

import sqlite3
import time
from pathlib import Path

import config

_DB_PATH = Path(__file__).parent / "jarvis_memory.db"  # shares the memory DB file


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_DB_PATH)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS usage_log ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, "
        "ts REAL NOT NULL, "
        "input_tokens INTEGER NOT NULL, "
        "output_tokens INTEGER NOT NULL, "
        "total_tokens INTEGER NOT NULL)"
    )
    return conn


def record_usage(response) -> None:
    """Call once per Gemini reply with the raw SDK response object. Reads
    real token counts off response.usage_metadata; does nothing if that's
    missing (e.g. an error response) so a logging hiccup never breaks an
    actual reply."""
    meta = getattr(response, "usage_metadata", None)
    if meta is None:
        return
    input_tokens = getattr(meta, "prompt_token_count", 0) or 0
    output_tokens = getattr(meta, "candidates_token_count", 0) or 0
    total_tokens = getattr(meta, "total_token_count", 0) or (input_tokens + output_tokens)

    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO usage_log (ts, input_tokens, output_tokens, total_tokens) VALUES (?, ?, ?, ?)",
            (time.time(), input_tokens, output_tokens, total_tokens),
        )
        conn.commit()
    finally:
        conn.close()


def _usage_since(seconds: float) -> list:
    cutoff = time.time() - seconds
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT total_tokens FROM usage_log WHERE ts >= ?", (cutoff,)
        ).fetchall()
    finally:
        conn.close()
    return [r[0] for r in rows]


def check_usage(minutes: int = 60) -> str:
    """Reports Gemini API usage: how many requests/tokens have actually
    been used, and roughly how many more tasks Jarvis can do in the next N
    minutes before hitting your plan's rate limits. Call this whenever the
    user asks about tokens, usage, quota, cost, or "how many things can you
    still do".

    Args:
        minutes: How far ahead to estimate remaining capacity for.
            Defaults to 60 (the next hour).
    """
    all_day = _usage_since(24 * 3600)
    last_minute = _usage_since(60)

    if not all_day:
        return (
            "No usage recorded yet this run -- I haven't made a Gemini "
            "request to measure yet. Ask me something first, then check again."
        )

    avg_tokens_per_task = sum(all_day) / len(all_day)
    requests_last_minute = len(last_minute)
    requests_today = len(all_day)

    rpd_left = max(config.GEMINI_RPD_LIMIT - requests_today, 0)
    tpm_tasks_per_minute = (
        config.GEMINI_TPM_LIMIT / avg_tokens_per_task if avg_tokens_per_task else float("inf")
    )
    tasks_per_minute_cap = min(config.GEMINI_RPM_LIMIT, tpm_tasks_per_minute)

    estimated_tasks_in_window = int(min(tasks_per_minute_cap * minutes, rpd_left))

    return (
        f"Roughly {estimated_tasks_in_window} more tasks in the next {minutes} minutes "
        f"at your configured limits -- averaging {avg_tokens_per_task:.0f} tokens per task, "
        f"{requests_today} of {config.GEMINI_RPD_LIMIT} daily requests used so far, "
        f"{requests_last_minute} in the last minute. These limits are the numbers set in "
        f"config.py for your tier, not a live figure from Google -- worth double-checking "
        f"against the Cloud Console quota page if it feels off."
    )
