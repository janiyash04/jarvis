"""Isolated bounded JSON storage with atomic replacement."""

import json
import os
from pathlib import Path
import re
import threading


_KEY = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")


class PluginStorage:
    def __init__(self, root: str | Path, *, max_bytes: int = 2_000_000):
        self._root = Path(root).resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._path = self._root / "data.json"
        self._max_bytes = max_bytes
        self._lock = threading.RLock()

    def _read(self) -> dict[str, object]:
        if not self._path.exists():
            return {}
        data = json.loads(self._path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Plugin storage root is invalid")
        return data

    def _write(self, data: dict[str, object]) -> None:
        encoded = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > self._max_bytes:
            raise ValueError("Plugin storage quota exceeded")
        temporary = self._path.with_suffix(".tmp")
        temporary.write_text(encoded, encoding="utf-8")
        os.replace(temporary, self._path)

    def get(self, key: str) -> object | None:
        if not _KEY.fullmatch(key):
            raise ValueError("Invalid plugin storage key")
        with self._lock:
            return self._read().get(key)

    def set(self, key: str, value: object) -> None:
        if not _KEY.fullmatch(key):
            raise ValueError("Invalid plugin storage key")
        json.dumps(value)
        with self._lock:
            data = self._read()
            data[key] = value
            self._write(data)

    def delete(self, key: str) -> bool:
        if not _KEY.fullmatch(key):
            raise ValueError("Invalid plugin storage key")
        with self._lock:
            data = self._read()
            existed = key in data
            data.pop(key, None)
            self._write(data)
            return existed

    def clear(self) -> None:
        with self._lock:
            self._write({})
