"""
Clipboard tools -- 2026-07-11 (blueprint Block 35).

Lets Jarvis read what's on the clipboard and write back to it, so the user can
say things like "clean up what I just copied", "turn the clipboard into a
table", or "summarise what I copied" -- Jarvis reads it, the model reasons over
it, and set_clipboard puts the result back ready to paste.

Uses win32clipboard from pywin32 (already a dependency), so no new install.
"""


def get_clipboard() -> str:
    """Reads the current text on the Windows clipboard and returns it. Call
    when the user refers to "what I just copied", "the clipboard", or asks you
    to do something with copied text.
    """
    from desktop.runtime import get_desktop_manager

    result = get_desktop_manager().clipboard.read()
    if result.error_code:
        return result.message
    text = result.data.get("text")
    return str(text) if text else "The clipboard is empty or doesn't have any text on it."


def set_clipboard(text: str) -> str:
    """Puts text onto the Windows clipboard so the user can paste it. Call
    after transforming/cleaning/formatting text the user wants back on their
    clipboard (e.g. you reformatted what they copied).

    Args:
        text: The text to copy to the clipboard.
    """
    from desktop.runtime import get_desktop_manager

    return get_desktop_manager().clipboard.write(text).message
