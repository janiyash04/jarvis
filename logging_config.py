"""
Sets up logging to a rotating log file (jarvis.log, next to this file).
Added 2026-07-10 -- a real, previously documented gap (PROJECT_STATE.md
Appendix §7): v1 used print() everywhere for status/errors, which is
silently lost the moment Jarvis runs via pythonw (the actual always-on
auto-start launch path, per start_jarvis.vbs and the Startup folder
shortcut) -- pythonw has no console at all, so every print() just vanishes
and there was no way to see why something failed after the fact.

Rather than rewrite every print() call in the codebase into logging calls
(a much bigger, riskier change than this pass calls for), configure()
tees stdout/stderr themselves into the log file. That means every existing
print() -- including ones inside voice.py, gemini_client.py, actions.py,
etc. -- is captured for free, in both run modes:
  - `python main.py`  : still prints to the visible console AND the file.
  - `pythonw main.py` : sys.stdout/stderr are None with no console to write
    to, so only the file capture applies -- which is exactly the case this
    exists to fix.
"""

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

_LOG_PATH = Path(__file__).parent / "jarvis.log"


class _TeeToLog:
    """A stdout/stderr replacement that writes to the original stream (if
    one exists -- it doesn't under pythonw) and appends to the log file."""

    def __init__(self, original, log_fn):
        self._original = original
        self._log_fn = log_fn
        self._buffer = ""

    def write(self, text: str) -> None:
        if self._original is not None:
            try:
                self._original.write(text)
            except Exception:
                pass
        self._buffer += text
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            if line.strip():
                self._log_fn(line)

    def flush(self) -> None:
        if self._original is not None:
            try:
                self._original.flush()
            except Exception:
                pass


def configure() -> None:
    root = logging.getLogger()
    if root.handlers:
        return  # already configured -- avoid duplicate handlers/tee on re-import
    root.setLevel(logging.INFO)

    file_handler = RotatingFileHandler(_LOG_PATH, maxBytes=2_000_000, backupCount=2, encoding="utf-8")
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    root.addHandler(file_handler)

    stdout_logger = logging.getLogger("stdout")
    stderr_logger = logging.getLogger("stderr")
    sys.stdout = _TeeToLog(sys.stdout, stdout_logger.info)
    sys.stderr = _TeeToLog(sys.stderr, stderr_logger.error)

    logging.getLogger(__name__).info("=== Jarvis starting -- logging to %s ===", _LOG_PATH)
