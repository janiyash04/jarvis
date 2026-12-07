"""
Desktop input control -- 2026-07-11 (blueprint Block 9, explicitly requested:
"i need to give it access just like you have it").

Direct mouse + keyboard control via pyautogui, exposed to the Gemini tool
loop. This deliberately REVERSES the previous system-prompt boundary that
said Jarvis could not click/scroll/type/fill forms -- the user has explicitly
opted in to full input control. Paired with look_at_screen (its eyes), this
lets Jarvis actually operate the UI: read the screen, decide where to act,
then act.

SAFETY MODEL (kept deliberately lightweight so it doesn't get in the way):
- pyautogui.FAILSAFE stays ON -- slamming the physical mouse into any screen
  corner instantly aborts whatever pyautogui is doing. This is the hard
  kill-switch and the reason a runaway loop can always be stopped by hand.
- A small pyautogui.PAUSE between actions keeps things human-paced and
  interruptible rather than firing faster than the eye can follow.
- No per-click voice confirmation (that would make real UI navigation
  unusable). Instead, the system prompt instructs the model to confirm out
  loud BEFORE clicking anything clearly destructive/irreversible -- a
  payment/purchase button, a delete/send/confirm on something that leaves the
  machine. Ordinary navigation just happens.

COORDINATES: all x/y are real screen pixels, origin top-left. get_screen_info()
reports the screen size and current cursor position so the model can plan.
Note the look_at_screen screenshot is downscaled if the display is larger than
1920x1080, so on a >1080p display the model should scale coordinates from what
it sees back up to real pixels (get_screen_info gives the true size).

HONESTY NOTE: written against pyautogui's standard API but NOT run on real
hardware here (no display/mouse in this environment). If a call fails, the
returned string carries the exception -- the most likely first-run issue is
DPI/coordinate scaling on a high-DPI or multi-monitor setup, or pyautogui not
being installed (`pip install pyautogui`), not a logic error.
"""

_pyautogui = None
_init_error = None


def _gui():
    """Lazily imports and configures pyautogui once. Returns the module, or
    None if it can't be loaded (headless machine, not installed) -- callers
    turn that into a spoken 'I can't control input right now' rather than
    crashing."""
    global _pyautogui, _init_error
    if _pyautogui is not None or _init_error is not None:
        return _pyautogui
    try:
        import pyautogui
        pyautogui.FAILSAFE = True   # mouse to a corner = abort. Hard kill-switch.
        pyautogui.PAUSE = 0.15      # brief, human-paced gap between actions
        _pyautogui = pyautogui
    except Exception as e:
        _init_error = e
    return _pyautogui


def _need_gui() -> str:
    return (
        "I can't control the mouse and keyboard right now -- the input-control "
        "library isn't available on this machine. Installing pyautogui enables it."
    )


def get_screen_info() -> str:
    """Reports the screen resolution and the current mouse cursor position.
    Call this BEFORE clicking or moving to plan real-pixel coordinates,
    especially right after look_at_screen (the screenshot may be scaled down;
    this gives the true screen size to scale back to).
    """
    from desktop.runtime import get_desktop_manager

    return get_desktop_manager().input.screen_snapshot().message


def get_active_window() -> str:
    """Returns the verified foreground window title and numeric handle.
    Call this before type_text, then pass its exact handle as target_window.
    """
    from desktop.runtime import get_desktop_manager

    try:
        window = get_desktop_manager().windows.get_active_window()
    except Exception as e:
        return f"Couldn't read the active window: {e}"
    if window is None:
        return "No foreground application window could be verified."
    return (
        f'Active window is "{window.title}" with handle {window.handle} '
        f"and process {window.process_id}."
    )


def move_mouse(x: int, y: int, duration: float = 0.3) -> str:
    """Moves the mouse cursor to an absolute screen position (top-left is
    0,0). Use it to hover, or to position before a click.

    Args:
        x: Target X in real screen pixels.
        y: Target Y in real screen pixels.
        duration: Seconds to glide there (a small value looks natural).
    """
    from desktop.runtime import get_desktop_manager

    return get_desktop_manager().input.move_mouse(x, y, duration=duration).message


def mouse_click(x: int = -1, y: int = -1, button: str = "left", clicks: int = 1) -> str:
    """Clicks the mouse. If x and y are given, moves there first, then clicks;
    if they're left at -1, clicks wherever the cursor currently is. Use this
    to press buttons, focus fields, follow links, select items, etc.

    IMPORTANT: before clicking anything clearly destructive or irreversible --
    a Buy/Pay/Purchase button, a Delete/Send/Confirm that acts on something
    real -- say what you're about to do and get a yes first. Ordinary
    navigation clicks don't need that.

    Args:
        x: X in real screen pixels, or -1 to click the current position.
        y: Y in real screen pixels, or -1 to click the current position.
        button: "left", "right", or "middle".
        clicks: 1 for a single click, 2 for a double-click.
    """
    from desktop.runtime import get_desktop_manager

    return get_desktop_manager().input.click(
        x=x,
        y=y,
        button=button,
        clicks=clicks,
    ).message


def mouse_drag(start_x: int, start_y: int, end_x: int, end_y: int, duration: float = 0.4) -> str:
    """Presses the left button at a start point, drags to an end point, and
    releases -- for moving windows/files, selecting a region, or sliders.

    Args:
        start_x: Start X in real screen pixels.
        start_y: Start Y in real screen pixels.
        end_x: End X in real screen pixels.
        end_y: End Y in real screen pixels.
        duration: Seconds for the drag motion.
    """
    from desktop.runtime import get_desktop_manager

    return get_desktop_manager().input.drag(
        (start_x, start_y),
        (end_x, end_y),
        duration=duration,
    ).message


def mouse_scroll(amount: int) -> str:
    """Scrolls the mouse wheel. Positive scrolls UP, negative scrolls DOWN.
    The magnitude is in wheel 'clicks' (e.g. 500 is a big scroll, 100 small).

    Args:
        amount: Positive to scroll up, negative to scroll down.
    """
    from desktop.runtime import get_desktop_manager

    return get_desktop_manager().input.scroll(amount).message


def type_text(text: str, target_window: int = 0, interval: float = 0.02) -> str:
    """Types only after focusing and verifying an exact native window handle.
    Call get_active_window after selecting the destination, then pass that
    handle here. If the window cannot be verified or focus changes, no further
    characters are entered.

    Args:
        text: The text to type.
        target_window: Exact numeric handle returned by get_active_window.
        interval: Seconds between keystrokes (small = fast but reliable).
    """
    from desktop.runtime import get_desktop_manager

    manager = get_desktop_manager()

    # 2026-10-09 (live log: "Typing was skipped because no verified target
    # window was supplied", twice in one turn): the model kept forgetting the
    # handle. With none given, use the window that's actually in front -- the
    # console/JARVIS checks below still refuse the wrong ones.
    if not target_window:
        try:
            active = manager.windows.get_active_window()
            target_window = int(getattr(active, "handle", 0) or 0)
        except Exception:
            target_window = 0

    # 2026-09-08 (diagnostic-verified): every keystroke method works, and every
    # one of them typed into cmd.exe, because the console JARVIS was launched
    # from still had focus. A handle for the console passes the "verified
    # window" check while being the wrong window entirely. Refuse it.
    try:
        import os
        from ui_task_runner import _CONSOLE_CLASSES

        for window in manager.windows.list_windows():
            if window.handle != target_window:
                continue
            if (window.class_name in _CONSOLE_CLASSES
                    or window.process_id == os.getpid()):
                return (
                    f"I won't type into the terminal ('{window.title}') -- that "
                    "is the window JARVIS is running in, not the target. Bring "
                    "the target window to the front first, then call "
                    "get_active_window again."
                )
            break
    except Exception:
        pass

    return manager.input.safe_type(
        text,
        target_window=target_window,
        interval=interval,
    ).message


def press_keys(keys: str) -> str:
    """Presses a single key or a keyboard shortcut. For a shortcut, join the
    keys with '+', e.g. "ctrl+c", "ctrl+shift+esc", "alt+tab", "win+d". For a
    single key use its name, e.g. "enter", "esc", "tab", "backspace", "f5",
    "up", "delete".

    Args:
        keys: A key name, or a '+'-joined combo like "ctrl+s".
    """
    combo = [k.strip().lower() for k in keys.replace(" ", "").split("+") if k.strip()]
    from desktop.runtime import get_desktop_manager

    return get_desktop_manager().input.press_keys(tuple(combo)).message


def release_input() -> str:
    """Release mouse buttons during an emergency stop."""
    from desktop.runtime import get_desktop_manager

    return get_desktop_manager().stop_input()
