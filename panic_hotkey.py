"""
Global panic hotkey -- 2026-07-21 (capability audit #2e: "a global low-level
keyboard listener ... a hotkey combo like ctrl+shift+alt+k").

The existing emergency stop (security/emergency_stop.py) is thorough -- it
fan-out-cancels speech, provider calls, camera, gesture, desktop input,
automation, watch mode and vision -- but it could only be triggered by SAYING
"stop". That's useless in the exact moment it's needed most: if JARVIS has gone
rogue on the mouse/keyboard, or is talking over you, a spoken command may not
land. This binds an OS-level keyboard hotkey straight to that same emergency
stop, so it works even while JARVIS is mid-action and ignoring you.

Default combo: Ctrl+Shift+Alt+K (override via PANIC_HOTKEY in .env).

Degrades gracefully: needs `pip install pynput`. If it isn't installed the
listener simply doesn't arm and everything else is unaffected -- the spoken
"stop" still works as before.
"""

import os
import threading

_DEFAULT_COMBO = "<ctrl>+<shift>+<alt>+k"
_listener = None
_lock = threading.Lock()
_on_trigger = None


def _fire() -> None:
    """Runs on pynput's listener thread when the combo is pressed."""
    print("[panic_hotkey] PANIC COMBO PRESSED -- triggering emergency stop.")
    try:
        from security.runtime import emergency_stop
        emergency_stop.trigger()
    except Exception as exc:
        print(f"[panic_hotkey] emergency stop failed: {exc}")
    cb = _on_trigger
    if cb is not None:
        try:
            cb()
        except Exception:
            pass


def start(on_trigger=None) -> str | None:
    """Arms the global hotkey. `on_trigger` is an optional extra callback (e.g.
    a dashboard flash) run after the emergency stop. Returns a status string,
    or None if pynput isn't available. Safe to call once at startup."""
    global _listener, _on_trigger
    with _lock:
        if _listener is not None:
            return "Panic hotkey already armed."
        _on_trigger = on_trigger
        combo = os.getenv("PANIC_HOTKEY", _DEFAULT_COMBO)
        try:
            from pynput import keyboard
        except Exception as exc:
            print(
                f"[panic_hotkey] pynput not installed ({exc}) -- global kill-hotkey "
                "OFF. Run `pip install pynput` to enable Ctrl+Shift+Alt+K. "
                "Spoken 'stop' still works."
            )
            return None
        try:
            _listener = keyboard.GlobalHotKeys({combo: _fire})
            _listener.daemon = True
            _listener.start()
        except Exception as exc:
            print(f"[panic_hotkey] Couldn't arm the global hotkey ({exc}).")
            _listener = None
            return None
    human = combo.replace("<", "").replace(">", "").replace("+", " + ").title()
    print(f"[panic_hotkey] Global kill-hotkey armed: {human}")
    return f"Panic hotkey armed ({human})."


def stop() -> None:
    """Disarms the listener (used on shutdown)."""
    global _listener
    with _lock:
        if _listener is not None:
            try:
                _listener.stop()
            except Exception:
                pass
            _listener = None
