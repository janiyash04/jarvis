"""Keeps Jarvis running (2026-11-01 production hardening).

start_jarvis.vbs launches THIS instead of main.py. It starts main.py and:
  * exit code 0   -> Jarvis quit on purpose (tray Quit, "quit", stop request): stop.
  * exit code 75  -> Jarvis asked to be restarted: start it again right away.
  * anything else -> a crash: log it and restart with back-off. More than
    five crashes in ten minutes means something is badly wrong -- stop and
    leave a note in logs\\watchdog.log instead of crash-looping.

Only one watchdog can run (named mutex), so double-clicking the launcher
twice never gives you two Jarvises.
"""
from __future__ import annotations

import datetime
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG = ROOT / "logs" / "watchdog.log"
RESTART_CODE = 75
MAX_CRASHES, WINDOW = 5, 600
BACKOFF = (3, 10, 30, 60, 120)


def log(msg: str) -> None:
    line = f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    try:
        LOG.parent.mkdir(exist_ok=True)
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def single_instance(name: str):
    """Hold a named Windows mutex for the life of the process; None if taken."""
    if os.name != "nt":
        return object()
    import ctypes
    handle = ctypes.windll.kernel32.CreateMutexW(None, False, name)
    if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        return None
    return handle


def decide(code: int, crashes: list[float], now: float) -> tuple[str, float]:
    """('stop'|'restart'|'give_up', delay_seconds) for a child exit code."""
    if code == 0:
        return "stop", 0.0
    if code == RESTART_CODE:
        return "restart", 1.0
    recent = [t for t in crashes if now - t < WINDOW]
    if len(recent) >= MAX_CRASHES:
        return "give_up", 0.0
    return "restart", float(BACKOFF[min(len(recent), len(BACKOFF) - 1)])


def main() -> int:
    if single_instance("Local\\JarvisWatchdog") is None:
        return 0  # already supervised
    env = dict(os.environ, JARVIS_SUPERVISED="1")
    crashes: list[float] = []
    log("watchdog started")
    while True:
        started = time.time()
        try:
            code = subprocess.call([sys.executable, str(ROOT / "main.py")], cwd=str(ROOT), env=env)
        except Exception as exc:
            log(f"couldn't start main.py: {exc}")
            code = 1
        now = time.time()
        if code not in (0, RESTART_CODE):
            crashes.append(now)
            log(f"Jarvis exited unexpectedly (code {code}) after {now - started:.0f}s")
        action, delay = decide(code, crashes, now)
        if action == "stop":
            log("Jarvis quit normally; watchdog stopping")
            return 0
        if action == "give_up":
            log(f"{MAX_CRASHES} crashes in {WINDOW // 60} minutes -- not restarting. Check jarvis.log.")
            return 1
        time.sleep(delay)


if __name__ == "__main__":
    sys.exit(main())
