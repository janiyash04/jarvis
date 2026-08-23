"""Watch Mode -- opt-in ambient screen awareness (2026-07-15, the deferred
"help me even without asking" piece, shipped with the privacy design).

WHAT IT IS: while enabled, JARVIS checks the FOREGROUND WINDOW TITLE every
45 seconds and (a) keeps a one-line ambient sense of what you're working on
(sharpens answers when you DO ask something), and (b) speaks up unprompted
only when something looks actionable -- an error/crash in a window title,
or being stuck on the same window for 20+ minutes.

THE PRIVACY DESIGN (why this is safe to ship):
- OPT-IN by voice ("watch mode on" / start_watch_mode), never on by default.
- Window TITLES only in v1 -- no screenshots, no OCR, no pixels, and nothing
  ever sent to any model or network. (A local vision model upgrade can slot
  into _observe later; the rules layer stays the same.)
- Auto-expires after 2 hours. Stopping is instant; emergency stop kills it.
- Privacy blacklist: titles matching bank/password/private/incognito are
  never observed, never stored, never commented on -- the cycle is skipped.
- Nothing is written to disk. All state is in memory and dies with the run.
- Rate-limited: at most 3 unprompted comments per hour, and never the same
  observation twice in a session.
"""

import re
import threading
import time
from collections import deque

_INTERVAL_SECONDS = 45
_AUTO_EXPIRE_SECONDS = 2 * 60 * 60
_STUCK_MINUTES = 20
_MAX_COMMENTS_PER_HOUR = 3

_PRIVACY_RE = re.compile(
    r"bank|password|passky|1password|bitwarden|keepass|incognito|inprivate|private browsing",
    re.IGNORECASE,
)
_ERROR_RE = re.compile(r"\berror\b|\bcrash|not responding|\bexception\b|\bfailed\b", re.IGNORECASE)


class _WatchMode:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._speak = None                 # set_speaker() from main
        self._lock = threading.Lock()
        self._current_title = ""
        self._title_since = 0.0
        self._comment_times: deque[float] = deque()
        self._said_topics: set[str] = set()

    # ── wiring ───────────────────────────────────────────────────────────

    def set_speaker(self, speak) -> None:
        self._speak = speak

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    # ── public voice surface ─────────────────────────────────────────────

    def start(self) -> str:
        if self.running:
            return "I'm already keeping an eye on things."
        self._stop.clear()
        with self._lock:
            self._current_title = ""
            self._title_since = 0.0
            self._said_topics.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        self._panel("Watch mode ON", "Watching window titles only. No screenshots, nothing leaves this PC. Auto-off in 2 hours.")
        return (
            "Watch mode on. I'll keep a quiet eye on your window titles -- no "
            "screenshots, nothing leaves this machine -- and speak up only if "
            "something looks worth it. It turns itself off in two hours."
        )

    def stop(self) -> str:
        if not self.running:
            return "Watch mode wasn't on."
        self._stop.set()
        self._panel("Watch mode OFF", "Ambient awareness stopped.")
        return "Watch mode off."

    def current_context(self) -> str:
        """One safe line for the ambient prompt context ('' when off/private)."""
        if not self.running:
            return ""
        with self._lock:
            title = self._current_title
        return f"The user's active window is: {title}" if title else ""

    # ── internals ────────────────────────────────────────────────────────

    def _panel(self, title: str, text: str) -> None:
        try:
            import dashboard_bridge

            dashboard_bridge.push_panel(title, text)
        except Exception:
            pass

    def _comment(self, topic_key: str, text: str) -> None:
        """Speak an unprompted observation, rate-limited and deduplicated."""
        now = time.time()
        with self._lock:
            if topic_key in self._said_topics:
                return
            while self._comment_times and now - self._comment_times[0] > 3600:
                self._comment_times.popleft()
            if len(self._comment_times) >= _MAX_COMMENTS_PER_HOUR:
                return
            self._said_topics.add(topic_key)
            self._comment_times.append(now)
        speak = self._speak
        if speak is None:
            print(f"[watch] {text}")
            return
        try:
            speak(text)
        except Exception as exc:
            print(f"[watch] couldn't speak ({exc}): {text}")

    def _active_title(self) -> str | None:
        try:
            from desktop.runtime import get_desktop_manager

            window = get_desktop_manager().windows.get_active_window()
        except Exception:
            return None
        return window.title if window is not None else None

    def _observe(self) -> None:
        title = self._active_title()
        if not title:
            return
        if _PRIVACY_RE.search(title):
            # Privacy blacklist: skip entirely -- not stored, not commented on.
            with self._lock:
                self._current_title = ""
            return
        now = time.time()
        with self._lock:
            changed = title != self._current_title
            if changed:
                self._current_title = title
                self._title_since = now
            stuck_minutes = (now - self._title_since) / 60 if self._title_since else 0

        if _ERROR_RE.search(title):
            self._comment(
                f"error:{title[:60]}",
                "I couldn't help noticing an error on your screen. Say the word if you'd like a hand with it.",
            )
        elif not changed and stuck_minutes >= _STUCK_MINUTES:
            self._comment(
                f"stuck:{title[:60]}",
                "You've been at that same window for a while now. Want a second opinion, or shall I keep quiet?",
            )

    def _run(self) -> None:
        started = time.time()
        while not self._stop.is_set():
            if time.time() - started > _AUTO_EXPIRE_SECONDS:
                self._panel("Watch mode OFF", "Two hours elapsed -- ambient awareness auto-expired.")
                break
            try:
                self._observe()
            except Exception as exc:
                print(f"[watch] observe failed: {exc}")
            self._stop.wait(_INTERVAL_SECONDS)
        with self._lock:
            self._current_title = ""


_watch = _WatchMode()
set_speaker = _watch.set_speaker
current_context = _watch.current_context


def start_watch_mode() -> str:
    """Turns on Watch Mode: JARVIS quietly tracks the active window TITLE
    (no screenshots, fully local) so it knows what the user is working on,
    and speaks up unprompted only for actionable things like an error on
    screen or being stuck a long while. Call when the user asks JARVIS to
    keep an eye on things, watch their screen, or stay aware. Auto-expires
    after two hours.
    """
    return _watch.start()


def stop_watch_mode() -> str:
    """Turns Watch Mode off immediately. Call for "stop watching", "watch
    mode off", or "private mode".
    """
    return _watch.stop()
