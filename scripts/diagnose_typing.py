"""Isolate WHY typing doesn't land, without JARVIS in the way.

Run this, then click into the box you want typed into. It tries four
increasingly low-level methods and tells you which ones actually produce
characters. That single answer tells us whether the problem is JARVIS, is
pyautogui, or is the web page refusing synthetic input.

    venv\\Scripts\\activate
    python scripts\\diagnose_typing.py

Nothing here touches JARVIS's code paths -- it is a plain harness, so a
result from it is evidence about the machine rather than about my
assumptions.
"""

import sys
import time


BANNER = """
======================================================================
 TYPING DIAGNOSTIC
======================================================================
 You have 8 seconds to click into the answer box you want to test.
 Each method types a DIFFERENT marker so you can see which arrived:

     method 1 (pyautogui.write)      types  111
     method 2 (pyautogui.press)      types  222
     method 3 (pynput controller)    types  333
     method 4 (clipboard + ctrl+v)   types  444

 Afterwards, tell me which numbers appeared in the box.
======================================================================
"""


def countdown(seconds: int = 8) -> None:
    for remaining in range(seconds, 0, -1):
        print(f"  starting in {remaining}... (click the target box now)", end="\r")
        time.sleep(1)
    print(" " * 60, end="\r")


def report(name: str, ok: bool, detail: str = "") -> None:
    mark = "OK  " if ok else "FAIL"
    print(f"  [{mark}] {name}{(' -- ' + detail) if detail else ''}")


def which_window_has_focus() -> str:
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        handle = user32.GetForegroundWindow()
        length = user32.GetWindowTextLengthW(handle)
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(handle, buffer, length + 1)
        return f"{buffer.value!r} (handle {handle})"
    except Exception as exc:
        return f"<could not read: {exc}>"


def method_pyautogui_write() -> None:
    import pyautogui

    pyautogui.write("111", interval=0.05)


def method_pyautogui_press() -> None:
    import pyautogui

    for key in "222":
        pyautogui.press(key)
        time.sleep(0.05)


def method_pynput() -> None:
    from pynput.keyboard import Controller

    keyboard = Controller()
    for char in "333":
        keyboard.type(char)
        time.sleep(0.05)


def method_clipboard_paste() -> None:
    import pyautogui
    import pyperclip  # ships with pyautogui's deps on Windows

    pyperclip.copy("444")
    pyautogui.hotkey("ctrl", "v")


def main() -> None:
    print(BANNER)
    countdown()

    print(f"\n  focused window at start: {which_window_has_focus()}\n")

    for name, function in (
        ("pyautogui.write", method_pyautogui_write),
        ("pyautogui.press", method_pyautogui_press),
        ("pynput Controller", method_pynput),
        ("clipboard + ctrl+v", method_clipboard_paste),
    ):
        try:
            function()
            report(name, True, "no error raised")
        except Exception as exc:
            report(name, False, f"{type(exc).__name__}: {exc}")
        time.sleep(0.6)

    print(f"\n  focused window at end:   {which_window_has_focus()}")
    print(
        "\n  Now look at the box. Report which of 111 / 222 / 333 / 444 arrived.\n"
        "  - none of them   -> the app is rejecting synthetic input, or focus\n"
        "                      is not where we think it is\n"
        "  - only 444       -> keystrokes are blocked but paste works; JARVIS\n"
        "                      should type via the clipboard instead\n"
        "  - some of them   -> we use whichever method worked\n"
    )


if __name__ == "__main__":
    if not sys.platform.startswith("win"):
        print("This diagnostic is for Windows.")
        raise SystemExit(1)
    main()
