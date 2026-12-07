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
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

_LOG_PATH = Path(__file__).parent / "jarvis.log"


# 2026-11-23 (live log): a Telegram network error printed the full request
# URL -- bot token included -- into jarvis.log. Secrets never reach the log.
_SECRET_PATTERNS = [
    (re.compile(r"bot\d{6,}:[A-Za-z0-9_-]{20,}"), "bot<telegram-token>"),
    (re.compile(r"\b(sk|gsk|pk|rk|xai|sk-or-v1|nvapi|AIza)[-_A-Za-z0-9]{16,}"), "<api-key>"),
    (re.compile(r"(?i)([?&](?:key|api_key|token|access_token)=)[^&\s'\"]+"), r"\1<redacted>"),
    (re.compile(r"(?i)(authorization:\s*bearer\s+)\S+"), r"\1<redacted>"),
]


def redact(text: str) -> str:
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class _RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
            cleaned = redact(message)
            if cleaned != message:
                record.msg, record.args = cleaned, ()
        except Exception:
            pass
        return True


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
                self._log_fn(redact(line))

    def isatty(self) -> bool:
        """Libraries (uvicorn, colorama) ask this; the log file is no terminal."""
        return False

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
    file_handler.addFilter(_RedactFilter())  # covers library loggers too (urllib3, httpx)
    root.addHandler(file_handler)

    stdout_logger = logging.getLogger("stdout")
    stderr_logger = logging.getLogger("stderr")
    sys.stdout = _TeeToLog(sys.stdout, stdout_logger.info)
    sys.stderr = _TeeToLog(sys.stderr, stderr_logger.error)

    # 2026-10-09 ("not a big fan of those google errors"): the log was mostly
    # one "HTTP Request ... 200 OK" line per model call plus "AFC is enabled"
    # and googleapiclient's file_cache warning -- noise that buried the lines
    # that matter. Successful requests are now silent; failed ones (429/503/
    # 504...) still show, and the model ladders log which model they fell to.
    class _OnlyFailedRequests(logging.Filter):
        def filter(self, record: logging.LogRecord) -> bool:
            msg = record.getMessage()
            return not (" 200 OK" in msg or " 204 No Content" in msg)

    logging.getLogger("httpx").addFilter(_OnlyFailedRequests())
    logging.getLogger("google_genai.models").setLevel(logging.WARNING)  # "AFC is enabled..."
    logging.getLogger("googleapiclient.discovery_cache").setLevel(logging.ERROR)  # file_cache warning
    logging.getLogger("faster_whisper").setLevel(logging.WARNING)  # "Processing audio..." on every utterance

    logging.getLogger(__name__).info("=== Jarvis starting -- logging to %s ===", _LOG_PATH)
