"""Lazy process-wide memory manager bound to the existing JARVIS database."""

from pathlib import Path
import threading

from .manager import MemoryManager
from .store import SQLiteMemoryStore


_DB_PATH = Path(__file__).resolve().parent.parent / "jarvis_memory.db"
_lock = threading.Lock()
_manager: MemoryManager | None = None


def get_manager() -> MemoryManager:
    global _manager
    if _manager is None:
        with _lock:
            if _manager is None:
                _manager = MemoryManager(SQLiteMemoryStore(_DB_PATH))
    return _manager


def configure_session(session_id: str) -> str:
    return get_manager().start_session(session_id)


def finish_session(session_id: str | None = None) -> None:
    get_manager().end_session(session_id)
