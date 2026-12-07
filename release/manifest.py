"""Explicit release allowlist; user data and secrets are excluded."""

from hashlib import sha256
from datetime import datetime, timezone
import os
from pathlib import Path

from .models import ReleaseFile, ReleaseManifest


PACKAGE_DIRECTORIES = (
    "assets", "automation", "browser", "core", "desktop", "diagnostics", "memory_system",
    "performance", "planner", "plugins", "prompts", "providers", "release",
    "scripts", "security", "tools", "ui_system", "verification", "vision",
)
ROOT_ASSETS = (
    "README.md", "RELEASE_NOTES.md", "VERSION", ".env.example", "requirements.txt",
    "shell.html", "start_jarvis.vbs", "hand_landmarker.task", "ffmpeg.exe", "ffprobe.exe",
)
VOICE_ASSETS = ("voices/jarvis-high.onnx", "voices/jarvis-high.onnx.json")
REQUIRED_ASSETS = {
    "main.py", "shell.html", "start_jarvis.vbs", "requirements.txt", ".env.example",
    "VERSION", "voices/jarvis-high.onnx", "voices/jarvis-high.onnx.json",
}
FORBIDDEN_NAMES = {
    ".env", "token.json", "credentials.json", "jarvis_memory.db", "jarvis_tasks.db",
    "jarvis_automation.db", "jarvis.log", "jarvis_ui_settings.json",
}


def _digest(path: Path) -> tuple[str, int]:
    hasher = sha256()
    size = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            size += len(chunk)
            hasher.update(chunk)
    return hasher.hexdigest(), size


def _category(relative: str) -> str:
    if relative.startswith("voices/"):
        return "voice_model"
    if relative.endswith((".html", ".wav", ".mp3", ".task", ".exe")):
        return "asset"
    if relative.endswith((".md", ".txt", ".example")) or relative == "VERSION":
        return "documentation"
    return "application"


class ReleaseManifestBuilder:
    def __init__(self, source_root: str | Path):
        self.root = Path(source_root).resolve()

    def discover(self) -> tuple[Path, ...]:
        candidates = set(self.root.glob("*.py"))
        for relative in ROOT_ASSETS + VOICE_ASSETS:
            path = self.root / relative
            if path.is_file():
                candidates.add(path)
        for directory in PACKAGE_DIRECTORIES:
            root = self.root / directory
            if root.is_dir():
                candidates.update(path for path in root.rglob("*") if path.is_file())
        accepted = []
        for path in candidates:
            resolved = path.resolve()
            if self.root not in resolved.parents or path.is_symlink():
                continue
            relative = resolved.relative_to(self.root).as_posix()
            parts = set(relative.split("/"))
            if "__pycache__" in parts or path.suffix in {".pyc", ".pyo"}:
                continue
            if path.name in FORBIDDEN_NAMES or any(part in {"venv", ".git", "storage", "diagnostic_exports", "backups"} for part in parts):
                continue
            accepted.append(resolved)
        return tuple(sorted(accepted, key=lambda item: item.relative_to(self.root).as_posix().casefold()))

    def build(self, version: str, *, minimum_upgrade_version: str = "1.0.0") -> ReleaseManifest:
        files = []
        paths = self.discover()
        relatives = {path.relative_to(self.root).as_posix() for path in paths}
        missing = sorted(REQUIRED_ASSETS.difference(relatives))
        if missing:
            raise FileNotFoundError(f"Required release assets are missing: {missing}")
        for path in paths:
            relative = path.relative_to(self.root).as_posix()
            digest, size = _digest(path)
            files.append(ReleaseFile(relative, digest, size, _category(relative)))
        source_epoch = max(0, int(os.getenv("SOURCE_DATE_EPOCH", "0")))
        created_at = datetime.fromtimestamp(source_epoch, timezone.utc)
        return ReleaseManifest(
            "JARVIS", version, minimum_upgrade_version, tuple(files),
            created_at=created_at,
        )
