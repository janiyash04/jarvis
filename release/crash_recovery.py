"""Persistent launch marker and conservative safe-mode decision."""

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path


@dataclass(frozen=True)
class LaunchState:
    consecutive_crashes: int
    safe_mode: bool
    active: bool


class CrashRecoveryManager:
    def __init__(self, state_path: str | Path, *, safe_mode_threshold: int = 3):
        if safe_mode_threshold <= 0:
            raise ValueError("safe_mode_threshold must be positive")
        self.path = Path(state_path).resolve()
        self.threshold = safe_mode_threshold

    def _load(self) -> dict[str, object]:
        if not self.path.is_file():
            return {"active": False, "consecutive_crashes": 0}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {"active": False, "consecutive_crashes": 0}
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return {"active": True, "consecutive_crashes": self.threshold}

    def _save(self, data: dict[str, object]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(temporary, self.path)

    def begin_launch(self) -> LaunchState:
        previous = self._load()
        crashes = max(0, int(previous.get("consecutive_crashes", 0)))
        if bool(previous.get("active")):
            crashes += 1
        safe_mode = crashes >= self.threshold
        self._save({
            "active": True,
            "consecutive_crashes": crashes,
            "safe_mode": safe_mode,
            "started_at": datetime.now(timezone.utc).isoformat(),
        })
        return LaunchState(crashes, safe_mode, True)

    def mark_clean_exit(self) -> LaunchState:
        self._save({
            "active": False,
            "consecutive_crashes": 0,
            "safe_mode": False,
            "clean_exit_at": datetime.now(timezone.utc).isoformat(),
        })
        return LaunchState(0, False, False)
