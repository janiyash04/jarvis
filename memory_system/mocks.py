"""Hardware- and filesystem-free memory construction for tests."""

from .manager import MemoryManager
from .store import SQLiteMemoryStore


def make_memory_manager() -> MemoryManager:
    return MemoryManager(SQLiteMemoryStore(":memory:"))
