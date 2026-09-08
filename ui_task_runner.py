"""
Local muscle executor -- 2026-07-21 (capability audit #2, the headline: "Gemini
as high-level project manager ... hands the checklist to a local execution loop
... checking back with Gemini only when a step is completed or an error/popup
appears").

THE PROBLEM this solves. Today every click and keystroke is its own Gemini tool
call -- a full model round-trip per mechanical action. A 12-step form-fill is 12
round-trips: slow, and it burns the quota that keeps 429-ing. That's Gemini
doing the muscle's job.

THE SPLIT. Gemini (the PM) plans the WHOLE sequence in ONE call and hands it
here as a JSON step list. This local loop runs the mechanical steps itself --
no model in the loop -- and only phones Gemini back when it finishes, or when a
step fails or the window state isn't what the plan expected (a popup, a wrong
screen). One planning call replaces N action round-trips.

SAFETY (this runs a batch of real input with less per-step oversight, so the
rails matter):
- Registered with the emergency stop: the panic hotkey (Ctrl+Shift+Alt+K) and
  spoken "stop" set a cancel flag the loop checks BETWEEN every step.
- `expect_window` checkpoints: the plan declares what window should be focused;
  if it isn't, the loop halts and reports instead of typing into the void.
- Hard step cap, and any primitive failure/exception halts + reports.
- The physical pyautogui corner-failsafe still aborts the underlying input.
- Destructive confirmation is unchanged: the model must still confirm anything
  irreversible before planning it into a step list.

HONEST LIMITATION. The plan must contain CONCRETE steps -- coordinates Gemini
read from look_at_screen, or (more robustly) keyboard-driven steps (tab/enter/
hotkeys) that don't depend on pixel positions. Robust local TARGET-FINDING (OCR
/ UI-automation so the loop can locate "the Save button" itself) is the staged
follow-up that removes the coordinate dependence; until then, keyboard-driven
plans are the reliable path and `expect_window` checkpoints catch drift.
NOT run on real hardware here -- the loop logic is sandbox-tested with stubs.
"""

import json
import threading
import time

_MAX_STEPS = 60
_STEP_PAUSE = 0.25          # settle time between steps
_cancel = threading.Event()
_cancel_registered = False


def _ensure_cancel_registered() -> None:
    """Wire the loop's cancel flag to the global emergency stop once, so the
    panic hotkey / 'stop' halt a run between steps."""
    global _cancel_registered
    if _cancel_registered:
        return
    try:
        from security.runtime import emergency_stop
        emergency_stop.register("ui_task_runner", lambda: _cancel.set())
        _cancel_registered = True
    except Exception:
        pass  # emergency stop unavailable -> loop still runs, just no remote cancel


def _active_window_title() -> str:
    try:
        from desktop.runtime import get_desktop_manager
        w = get_desktop_manager().windows.get_active_window()
        return w.title if w is not None else ""
    except Exception:
        return ""


def _active_window_handle():
    try:
        from desktop.runtime import get_desktop_manager
        w = get_desktop_manager().windows.get_active_window()
        return w.handle if w is not None else None
    except Exception:
        return None


# Window classes of the consoles JARVIS is typically launched from. Typing
# into one of these is almost never what a plan means -- it means the target
# window never got focus and the keystrokes are about to land on the command
# prompt. 2026-09-08: a standalone diagnostic proved every input method works
# perfectly; all four of them typed straight into cmd.exe because that is
# what was focused. The "verified handle" check was being satisfied by the
# wrong window.
_CONSOLE_CLASSES = {
    "ConsoleWindowClass",              # classic cmd.exe / conhost
    "CASCADIA_HOSTING_WINDOW_CLASS",   # Windows Terminal
    "PseudoConsoleWindow",
}


def _active_window():
    try:
        from desktop.runtime import get_desktop_manager
        return get_desktop_manager().windows.get_active_window()
    except Exception:
        return None


def _is_console(window) -> bool:
    if window is None:
        return False
    if getattr(window, "class_name", "") in _CONSOLE_CLASSES:
        return True
    try:
        import os
        return int(getattr(window, "process_id", -1)) == os.getpid()
    except Exception:
        return False


def _find_window(title_contains: str):
    """Best visible window whose title contains the text (case-insensitive).

    Prefers a window that is not minimized, so 'Chrome' resolves to the one
    you can see rather than a background instance.
    """
    needle = (title_contains or "").strip().lower()
    if not needle:
        return None
    try:
        from desktop.runtime import get_desktop_manager
        windows = get_desktop_manager().windows.list_windows()
    except Exception:
        return None
    matches = [w for w in windows if needle in (w.title or "").lower()]
    if not matches:
        return None
    matches.sort(key=lambda w: (bool(getattr(w, "minimized", False)),
                                not bool(getattr(w, "active", False))))
    return matches[0]


def _focus_window(title_contains: str) -> tuple[bool, str, int | None]:
    """Bring a window to the foreground and confirm it actually got there."""
    target = _find_window(title_contains)
    if target is None:
        return False, f"no visible window has '{title_contains}' in its title", None
    try:
        from desktop.runtime import get_desktop_manager
        outcome = get_desktop_manager().windows.focus_and_verify(target.handle)
    except Exception as exc:
        return False, f"couldn't focus '{target.title}': {exc}", None
    if not outcome.verified:
        return False, f"couldn't bring '{target.title}' to the front: {outcome.message}", None
    return True, f"focused '{target.title}'", target.handle


def _looks_failed(message: str) -> bool:
    m = (message or "").lower()
    return any(s in m for s in (
        "couldn't", "could not", "can't", "cannot", "failed", "no foreground",
        "outside the", "isn't available", "not available",
    ))


# ── one step ─────────────────────────────────────────────────────────────
def _run_step(step: dict) -> tuple[bool, str]:
    """Runs a single step. Returns (ok, detail). Never raises."""
    action = str(step.get("action", "")).lower().strip()
    try:
        import desktop_control as dc
    except Exception as exc:
        return False, f"input control unavailable ({exc})"

    # Click-preview (audit #3): flash a box where we're about to act, then a
    # brief beat so the user can see it (and hit the panic hotkey if wrong).
    if action in ("click", "double_click", "right_click", "move") and "x" in step and "y" in step:
        try:
            import dashboard_bridge
            dashboard_bridge.push_click_target(int(step["x"]), int(step["y"]))
            time.sleep(0.45)
        except Exception:
            pass

    try:
        if action in ("note", "comment"):
            return True, f"(note: {step.get('text', '')})"

        if action == "wait":
            time.sleep(min(10.0, float(step.get("seconds", 0.5))))
            return True, "waited"

        if action == "expect_window":
            want = str(step.get("contains", "")).lower()
            title = _active_window_title()
            if want and want not in title.lower():
                return False, f"expected a window containing '{want}', but the active window is '{title or 'unknown'}'"
            return True, f"window ok ('{title}')"

        if action == "move":
            return True, dc.move_mouse(int(step["x"]), int(step["y"]))

        if action in ("click", "double_click", "right_click"):
            x = int(step.get("x", -1))
            y = int(step.get("y", -1))
            button = "right" if action == "right_click" else str(step.get("button", "left"))
            clicks = 2 if action == "double_click" else int(step.get("clicks", 1))
            msg = dc.mouse_click(x=x, y=y, button=button, clicks=clicks)
            return (not _looks_failed(msg)), msg

        if action == "scroll":
            return True, dc.mouse_scroll(int(step.get("amount", 0)))

        if action == "drag":
            msg = dc.mouse_drag(int(step["start_x"]), int(step["start_y"]),
                                int(step["end_x"]), int(step["end_y"]))
            return (not _looks_failed(msg)), msg

        if action in ("press", "hotkey", "key"):
            msg = dc.press_keys(str(step.get("keys", "")))
            return (not _looks_failed(msg)), msg

        if action == "focus":
            # Explicitly bring the target window forward before acting on it.
            ok, detail, _handle = _focus_window(str(step.get("window_contains", "")))
            return ok, detail

        if action == "type":
            # Optionally focus the intended window first. Without this the
            # plan relied on a preceding click having transferred focus,
            # which is exactly what failed on 2026-09-08.
            wanted = str(step.get("window_contains", "")).strip()
            if wanted:
                ok, detail, _handle = _focus_window(wanted)
                if not ok:
                    return False, detail

            # type_text needs a VERIFIED focused window handle, so resolve it
            # live; refuse (halt) if none can be verified.
            window = _active_window()
            handle = getattr(window, "handle", None)
            if not handle:
                return False, "couldn't verify a focused window to type into"

            # The guard that matters: never type into the console JARVIS is
            # running from. A verified handle for the wrong window is not
            # verification, it is a well-documented way to put the answer on
            # the command prompt.
            if _is_console(window):
                return False, (
                    f"the terminal ('{window.title}') still has focus, not the "
                    "target. Add a {\"action\":\"focus\",\"window_contains\":"
                    "\"<window title>\"} step, or pass \"window_contains\" on "
                    "this type step, so the right window is in front first."
                )

            msg = dc.type_text(str(step.get("text", "")), target_window=handle)
            return (not _looks_failed(msg)), msg

        return False, f"unknown action '{action}'"
    except Exception as exc:
        return False, f"{action} raised: {exc}"


# ── the loop ─────────────────────────────────────────────────────────────
def _run(steps: list) -> str:
    _ensure_cancel_registered()
    _cancel.clear()
    total = len(steps)
    if total > _MAX_STEPS:
        return f"That plan has {total} steps, over the {_MAX_STEPS}-step limit for one run. Break it into smaller runs."

    for i, step in enumerate(steps, 1):
        if _cancel.is_set():
            return (f"Stopped at step {i} of {total} — emergency stop was triggered. "
                    "Nothing further ran.")
        ok, detail = _run_step(step)
        if not ok:
            title = _active_window_title()
            return (
                f"Paused at step {i} of {total} "
                f"(action '{step.get('action')}'): {detail}. "
                f"The focused window is '{title or 'unknown'}'. "
                "The rest of the plan did not run — reassess and send a corrected "
                "continuation if you still want to proceed."
            )
        time.sleep(_STEP_PAUSE)

    return f"Done — ran all {total} steps of the plan successfully."


def run_ui_steps(steps_json: str, goal: str = "") -> str:
    """Executes a whole planned UI sequence LOCALLY in one shot, instead of one
    tool round-trip per click/keystroke. Plan the entire task first (using
    look_at_screen for any coordinates, or keyboard-driven steps), then hand the
    full sequence here as a JSON list. The local loop runs it and only reports
    back — so you're only re-engaged when it finishes, fails, or the window
    isn't what the plan expected. Prefer this for any multi-step UI task
    (filling a form, a repetitive click/type sequence). Still confirm anything
    destructive BEFORE planning it into steps.

    Pass `goal` (a plain-language sentence of what the sequence is meant to
    accomplish); a quick local critic double-checks the plan against it before
    anything runs, and rejects an obviously wrong or unsafe plan.

    Each step is an object with an "action":
      - "click" / "double_click" / "right_click": optional "x","y" (real screen
        pixels; omit to click the current position), "button", "clicks".
      - "move": "x","y".   "scroll": "amount" (+up/-down).
      - "drag": "start_x","start_y","end_x","end_y".
      - "focus": "window_contains" — bring the window whose title contains
        this text to the front and confirm it is focused. USE THIS before
        typing into a browser or app; a click does not reliably transfer
        focus away from the terminal.
      - "type": "text", optional "window_contains" — typed into the focused
        window. Refuses to type into the console JARVIS runs from.
      - "press" / "hotkey": "keys" e.g. "enter" or "ctrl+s".
      - "wait": "seconds".
      - "expect_window": "contains" — a checkpoint; the focused window title must
        contain this text or the run halts (catches popups / wrong screen).
      - "note": "text" — a no-op comment for readability.

    Args:
        steps_json: A JSON array of step objects, e.g.
            '[{"action":"expect_window","contains":"Notepad"},
              {"action":"type","text":"Hello"},
              {"action":"hotkey","keys":"ctrl+s"}]'
    """
    try:
        steps = json.loads(steps_json)
    except Exception as exc:
        return f"I couldn't read the step plan as JSON ({exc}). Send a JSON array of step objects."
    if not isinstance(steps, list) or not steps:
        return "The plan must be a non-empty JSON array of step objects."
    if not all(isinstance(s, dict) for s in steps):
        return "Every step must be a JSON object with an 'action' field."

    # Pre-execution critic (audit #5): a quick second-model review of the plan
    # against the goal. Fail-open -- approves if no critic is reachable.
    if any(str(s.get("action", "")).lower() in _ACTIONY for s in steps):
        try:
            import critic
            approved, reason = critic.critique(goal, steps_json)
            if not approved:
                return (f"Held back — the safety check flagged this plan: {reason}. "
                        "Revise the steps (or restate the goal) and try again.")
        except Exception:
            pass  # critic problems must never block the primary path

    result = _run(steps)
    # Learning loop (mind.py): record how it went so similar future tasks can
    # retrieve the lesson. Failures are the valuable ones.
    try:
        import mind
        if result.startswith("Paused"):
            mind.record_episode(goal or "a UI task", "failed", result)
        elif result.startswith("Done"):
            mind.record_episode(goal or "a UI task", "success", "")
    except Exception:
        pass
    return result


# actions that actually touch the machine (used to decide whether to critique)
_ACTIONY = {"click", "double_click", "right_click", "type", "press", "hotkey",
            "key", "drag", "scroll", "move"}
