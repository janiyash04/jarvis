"""
Proactive vitals monitor -- 2026-07-21 (capability audit #7: "always aware of
the state of the room ... if CPU is going high or API limit is about to end it
should say it").

sysinfo/diagnostics already READ the machine's vitals, but nothing ever spoke
up about them on its own. This is a slow interoception tick: every 60s it reads
CPU, RAM, battery and the remaining Gemini daily budget, and voices ONE short,
rate-limited warning when something crosses a threshold. It's the "sense of its
own internal state" from the brain design chat -- an afferent signal that
actually reaches the user, not another silent dashboard number.

Kept deliberately quiet and safe, mirroring watch_mode's discipline:
- OFF unless a speaker is wired (main sets it) and start() is called.
- At most 3 spoken warnings per hour, and never the same condition twice within
  a cooldown, so it never nags.
- Sustained conditions only (CPU must be high on two consecutive ticks) to
  ignore harmless momentary spikes.
- Reads only; it never acts. It offers; the user decides.
"""

import json
import os
import threading
import time
from collections import deque
from pathlib import Path

_INTERVAL_SECONDS = 60
_MAX_WARNINGS_PER_HOUR = 3
_REPEAT_COOLDOWN_SECONDS = 15 * 60  # don't repeat the same condition for 15 min
# 2026-11-14 (live log): "Memory's up at 90 percent" every 15 minutes from
# midnight to 1:30 am while nobody was at the PC, and again after every
# restart (the cooldown lived in memory). Now: RAM repeats at most every 2 h
# unless it got clearly worse, cooldowns survive restarts, and nothing is said
# when nobody has touched the keyboard or mouse for 10 minutes.
_COOLDOWNS = {"ram": 6 * 3600, "cpu": 30 * 60}
# 2026-11-18: every launch opened with "Memory's up at 9x percent" -- RAM is
# always busy right after login. Say nothing in the first 10 minutes.
_STARTUP_GRACE = 10 * 60
_STARTED_AT = __import__("time").time()
_WORSE_BY = 4                     # points: a clearly worse reading may repeat sooner
_AWAY_SECONDS = 10 * 60
_STATE_FILE = Path(__file__).with_name("jarvis_vitals.json")


def _user_idle_seconds() -> float:
    """Seconds since the last keyboard/mouse input on Windows (0 elsewhere)."""
    if os.name != "nt":
        return 0.0
    try:
        import ctypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(info)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        return max(0.0, (ctypes.windll.kernel32.GetTickCount() - info.dwTime) / 1000.0)
    except Exception:
        return 0.0

# Thresholds
_CPU_HIGH = 90          # percent, sustained over two ticks
_RAM_HIGH = 90          # percent
_BATTERY_LOW = 15       # percent, only when unplugged
_ENERGY_LOW = 0.12      # fraction of Gemini daily budget remaining


class _VitalsMonitor:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread = None
        self._speak = None
        self._lock = threading.Lock()
        self._warn_times = deque()      # timestamps of recent spoken warnings
        self._last_said = {}            # condition-key -> timestamp
        self._last_level = {}           # condition-key -> reading when last said
        try:
            saved = json.loads(_STATE_FILE.read_text(encoding="utf-8"))
            self._last_said = {k: float(v) for k, v in saved.get("said", {}).items()}
            self._last_level = {k: float(v) for k, v in saved.get("level", {}).items()}
        except Exception:
            pass
        self._cpu_high_streak = 0

    def set_speaker(self, speak) -> None:
        self._speak = speak

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> str:
        if self.running:
            return "Already keeping an eye on the vitals."
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return "Vitals monitoring on."

    def stop(self) -> str:
        self._stop.set()
        return "Vitals monitoring off."

    # ── speak, rate-limited + deduplicated ───────────────────────────────
    def _save(self) -> None:
        try:
            _STATE_FILE.write_text(json.dumps({"said": self._last_said, "level": self._last_level}), encoding="utf-8")
        except Exception:
            pass

    def _warn(self, key: str, text: str, level: float | None = None) -> None:
        try:
            import game_mode
            if game_mode.active():
                return  # don't talk over a game
        except Exception:
            pass
        if _user_idle_seconds() > _AWAY_SECONDS:
            return  # nobody's at the PC to hear it
        if time.time() - _STARTED_AT < _STARTUP_GRACE:
            return
        now = time.time()
        with self._lock:
            last = self._last_said.get(key, 0)
            cooldown = _COOLDOWNS.get(key, _REPEAT_COOLDOWN_SECONDS)
            worse = (level is not None and key in self._last_level
                     and level >= self._last_level[key] + _WORSE_BY)
            if now - last < cooldown and not (worse and now - last >= _REPEAT_COOLDOWN_SECONDS):
                return
            while self._warn_times and now - self._warn_times[0] > 3600:
                self._warn_times.popleft()
            if len(self._warn_times) >= _MAX_WARNINGS_PER_HOUR:
                return
            self._last_said[key] = now
            if level is not None:
                self._last_level[key] = level
            self._warn_times.append(now)
            self._save()
        speak = self._speak
        if speak is None:
            print(f"[vitals] {text}")
            return
        try:
            speak(text)
        except Exception as exc:
            print(f"[vitals] couldn't speak ({exc}): {text}")

    # ── one observation pass ─────────────────────────────────────────────
    def _check(self) -> None:
        try:
            import game_mode
            if game_mode.active():
                return  # no typeperf polling while gaming
        except Exception:
            pass
        try:
            import sysinfo
        except Exception:
            return

        # CPU -- sustained only
        try:
            cpu = sysinfo._cpu_percent(timeout=4)
        except Exception:
            cpu = None
        if cpu is not None and cpu >= _CPU_HIGH:
            self._cpu_high_streak += 1
        else:
            self._cpu_high_streak = 0
        if self._cpu_high_streak >= 2 and cpu is not None:
            self._warn(
                "cpu",
                f"Heads up — the CPU's been pinned near {cpu} percent for a couple of "
                "minutes. Want me to run a diagnostic and see what's eating it?",
            )

        # RAM
        try:
            load, used_gb, total_gb = sysinfo._ram()
        except Exception:
            load = None
        if load is not None and load >= _RAM_HIGH:
            self._warn(
                "ram",
                f"Memory's up at {load} percent — things may start to crawl. "
                "Shall I flag the heaviest processes?",
                level=load,
            )

        # Battery -- only when unplugged
        try:
            pct, plugged = sysinfo._battery()
        except Exception:
            pct, plugged = None, None
        if pct is not None and not plugged and pct <= _BATTERY_LOW:
            self._warn(
                "battery",
                f"Battery's down to {pct} percent and you're off the charger.",
            )

        # Gemini daily budget
        try:
            import router
            energy = router.gemini_energy()
        except Exception:
            energy = 1.0
        if energy <= _ENERGY_LOW:
            self._warn(
                "energy",
                "We're down to the last sliver of today's Gemini budget — I'll lean "
                "on the local model from here so I don't go quiet on you.",
            )

    def _run(self) -> None:
        # A short settle before the first check so startup spikes don't warn.
        self._stop.wait(20)
        while not self._stop.is_set():
            try:
                self._check()
            except Exception as exc:
                print(f"[vitals] check failed: {exc}")
            self._stop.wait(_INTERVAL_SECONDS)


_monitor = _VitalsMonitor()
set_speaker = _monitor.set_speaker
start = _monitor.start
stop = _monitor.stop
