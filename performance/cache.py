"""Small bounded TTL cache for measured read-only hot paths."""

from collections import OrderedDict
import threading
import time
from typing import Callable, Generic, TypeVar


K = TypeVar("K")
V = TypeVar("V")
_MISSING = object()


class TTLCache(Generic[K, V]):
    def __init__(self, ttl_seconds: float, *, max_entries: int = 32, clock=time.monotonic):
        if ttl_seconds < 0:
            raise ValueError("ttl_seconds cannot be negative")
        if max_entries <= 0:
            raise ValueError("max_entries must be positive")
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._clock = clock
        self._values: OrderedDict[K, tuple[float, V]] = OrderedDict()
        self._lock = threading.RLock()

    def get(self, key: K, default=None):
        now = self._clock()
        with self._lock:
            item = self._values.get(key, _MISSING)
            if item is _MISSING:
                return default
            expires_at, value = item
            if now >= expires_at:
                self._values.pop(key, None)
                return default
            self._values.move_to_end(key)
            return value

    def get_or_compute(self, key: K, factory: Callable[[], V]) -> V:
        value = self.get(key, _MISSING)
        if value is not _MISSING:
            return value
        computed = factory()
        with self._lock:
            self._values[key] = (self._clock() + self.ttl_seconds, computed)
            self._values.move_to_end(key)
            while len(self._values) > self.max_entries:
                self._values.popitem(last=False)
        return computed

    def invalidate(self, key: K | None = None) -> None:
        with self._lock:
            if key is None:
                self._values.clear()
            else:
                self._values.pop(key, None)

    def __len__(self) -> int:
        with self._lock:
            return len(self._values)
