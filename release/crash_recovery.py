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


def _ended_by_shutdown(previous: dict, boot_time: datetime | None) -> bool:
    if boot_time is None:
        return False
    try:
        started = datetime.fromisoformat(str(previous.get("started_at")))
    except (TypeError, ValueError):
        return False
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    if boot_time.tzinfo is None:
        boot_time = boot_time.replace(tzinfo=timezone.utc)
    return started < boot_time


def system_boot_time() -> datetime | None:
    """When Windows last shut down or started (None elsewhere).

    2026-11-18 (live log): safe mode again after three normal evenings. With
    Fast Startup, "Shut down" hibernates the kernel, so uptime never resets
    and the boot-time check missed every shutdown. The System event log does
    record them: 1074 (shutdown/restart requested), 6006 (event log stopped,
    i.e. clean shutdown), 13 (Kernel-General: OS shutting down) and 27
    (Kernel-Boot, also logged on Fast Startup boots). The newest of those is
    the moment a run that started earlier was ended by Windows, not a crash."""
    if os.name != "nt":
        return None
    newest = None
    try:
        import subprocess
        q = "*[System[(EventID=1074 or EventID=6006 or EventID=13 or EventID=27)]]"
        out = subprocess.run(["wevtutil", "qe", "System", f"/q:{q}", "/c:1", "/rd:true", "/f:xml"],
                             capture_output=True, text=True, timeout=8,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        import re
        m = re.search(r"SystemTime=['\"]([^'\"]+)['\"]", out or "")
        if m:
            stamp = m.group(1).rstrip("Z")
            stamp = stamp[:26]  # drop sub-microsecond digits
            newest = datetime.fromisoformat(stamp).replace(tzinfo=timezone.utc)
    except Exception:
        newest = None
    try:
        import ctypes
        from datetime import timedelta
        k = ctypes.windll.kernel32
        k.GetTickCount64.restype = ctypes.c_ulonglong
        boot = datetime.now(timezone.utc) - timedelta(milliseconds=k.GetTickCount64())
        newest = max(newest, boot) if newest else boot
    except Exception:
        pass
    return newest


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

    def begin_launch(self, boot_time: datetime | None = None) -> LaunchState:
        """`boot_time`: when the PC last started. A run that began before the
        current boot ended because the PC shut down or restarted -- not a
        crash. 2026-11-14 (live log): three ordinary PC shutdowns put Jarvis
        in safe mode for days, with the dashboard's news and stats paused."""
        previous = self._load()
        crashes = max(0, int(previous.get("consecutive_crashes", 0)))
        if bool(previous.get("active")) and not _ended_by_shutdown(previous, boot_time):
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
