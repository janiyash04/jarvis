"""
Demonstration recorder -- 2026-07-21 (capability audit #11: "a background
logging script that records exact OS input, so when I demonstrate a task JARVIS
remembers it accurately with the key bindings and can perform it").

You SHOW JARVIS a task once; it captures the raw mouse clicks and keystrokes via
pynput and turns them into a step list in the SAME schema the muscle executor
(ui_task_runner) runs. So a demonstration becomes a replayable plan -- record
once, replay by name any time.

Complements automation/recorder.py (which records high-level verified TOOL calls
-- robust but coarse). This is the pixel/keystroke level the audit asked for.

Saved to demos/<name>.json. Replay routes through ui_task_runner.run_ui_steps,
so it inherits ALL its safety rails (emergency-stop cancel, step cap, the panic
hotkey). Needs `pip install pynput`; degrades to a clear message without it.

HONEST LIMITATION: raw-coordinate playback is brittle if windows move or the
layout changes between record and replay -- keyboard-driven demos replay far
more reliably than click-heavy ones, and OCR targeting (find_text_on_screen) is
the sturdier long-term path. Timing/modifier chords are approximated.
"""

import json
import threading
from pathlib import Path

_DEMOS_DIR = Path(__file__).parent / "demos"
_lock = threading.Lock()
_listeners = None
_steps = []
_typing_buffer = []
_recording_name = None

# printable keys accumulate into a "type" step; these flush + become "press".
_SPECIAL = {
    "Key.enter": "enter", "Key.tab": "tab", "Key.space": "space",
    "Key.backspace": "backspace", "Key.esc": "esc", "Key.delete": "delete",
    "Key.up": "up", "Key.down": "down", "Key.left": "left", "Key.right": "right",
    "Key.home": "home", "Key.end": "end",
}


def _flush_typing():
    global _typing_buffer
    if _typing_buffer:
        _steps.append({"action": "type", "text": "".join(_typing_buffer)})
        _typing_buffer = []


def start_demo_recording(name: str) -> str:
    """Starts recording a demonstration: JARVIS captures your mouse clicks and
    keystrokes into a replayable routine. Call when the user says they'll SHOW
    or DEMONSTRATE a task for JARVIS to learn. Stop with stop_demo_recording.

    Args:
        name: A short name to save the demonstration under.
    """
    global _listeners, _steps, _typing_buffer, _recording_name
    with _lock:
        if _listeners is not None:
            return "I'm already recording a demonstration. Say stop first."
        try:
            from pynput import mouse, keyboard
        except Exception as exc:
            return (f"I can't record input -- pynput isn't installed ({exc}). "
                    "`pip install pynput` enables demonstration recording.")
        _steps = []
        _typing_buffer = []
        _recording_name = name.strip() or "demo"

        def on_click(x, y, button, pressed):
            if not pressed:
                return
            with _lock:
                _flush_typing()
                btn = "right" if str(button).endswith("right") else "left"
                _steps.append({"action": "click", "x": int(x), "y": int(y), "button": btn})

        def on_press(key):
            with _lock:
                try:
                    ch = key.char
                except AttributeError:
                    ch = None
                if ch is not None:
                    _typing_buffer.append(ch)
                else:
                    name_ = _SPECIAL.get(str(key))
                    if name_:
                        _flush_typing()
                        _steps.append({"action": "press", "keys": name_})
                    # other modifiers/keys are dropped (approximate capture)

        ml = mouse.Listener(on_click=on_click)
        kl = keyboard.Listener(on_press=on_press)
        ml.daemon = kl.daemon = True
        ml.start()
        kl.start()
        _listeners = (ml, kl)
    return (f"Recording '{_recording_name}'. Go ahead and show me -- click and type "
            "the task. Say 'stop recording' when you're done.")


def stop_demo_recording() -> str:
    """Stops recording and saves the demonstration for replay. Call when the
    user is done demonstrating."""
    global _listeners, _recording_name
    with _lock:
        if _listeners is None:
            return "I wasn't recording anything."
        ml, kl = _listeners
        try:
            ml.stop(); kl.stop()
        except Exception:
            pass
        _listeners = None
        _flush_typing()
        steps = list(_steps)
        name = _recording_name or "demo"
    if not steps:
        return "I didn't capture any actions, so I saved nothing."
    _DEMOS_DIR.mkdir(exist_ok=True)
    path = _DEMOS_DIR / f"{name}.json"
    path.write_text(json.dumps(steps, indent=2), encoding="utf-8")
    return (f"Saved the demonstration '{name}' with {len(steps)} steps. "
            f"Say 'run the {name} demo' to replay it.")


def replay_demo(name: str) -> str:
    """Replays a previously demonstrated task by name, through the safe step
    executor. Call when the user asks to run/replay a demonstration.

    Args:
        name: The demonstration name saved during recording.
    """
    stem = name.strip().removesuffix(".json")
    path = _DEMOS_DIR / f"{stem}.json"
    if not path.exists():
        return f"I don't have a demonstration called '{name}'. Try list_demos."
    try:
        steps = path.read_text(encoding="utf-8")
        import ui_task_runner
        return ui_task_runner.run_ui_steps(steps, goal=f"replay the '{stem}' demonstration")
    except Exception as exc:
        return f"I couldn't replay '{name}': {exc}"


def list_demos() -> str:
    """Lists saved demonstrations available to replay."""
    if not _DEMOS_DIR.exists():
        return "No saved demonstrations yet."
    files = sorted(p.stem for p in _DEMOS_DIR.glob("*.json"))
    return "Saved demonstrations: " + ", ".join(files) if files else "No saved demonstrations yet."
