"""Owned, reversible Windows Startup launcher management."""

from dataclasses import dataclass
import os
from pathlib import Path


MARKER = "JARVIS_STARTUP_MANAGED=1"


def default_startup_directory() -> Path:
    appdata = os.getenv("APPDATA")
    if not appdata:
        raise RuntimeError("APPDATA is unavailable")
    return Path(appdata) / "Microsoft/Windows/Start Menu/Programs/Startup"


@dataclass(frozen=True)
class StartupStatus:
    enabled: bool
    launcher: str


class StartupManager:
    def __init__(self, startup_directory: str | Path | None = None):
        self.directory = Path(startup_directory).resolve() if startup_directory else default_startup_directory().resolve()
        self.launcher = self.directory / "JARVIS.vbs"

    def enable(self, install_root: str | Path) -> StartupStatus:
        root = Path(install_root).resolve()
        launcher = root / "start_jarvis.vbs"
        if not launcher.is_file():
            raise FileNotFoundError("start_jarvis.vbs is missing from the installation")
        self.directory.mkdir(parents=True, exist_ok=True)
        content = (
            f"' {MARKER}\n"
            "Set Shell = CreateObject(\"WScript.Shell\")\n"
            f"Shell.Run \"wscript.exe \"\"{launcher}\"\"\", 0, False\n"
        )
        temporary = self.launcher.with_suffix(".tmp")
        temporary.write_text(content, encoding="utf-8")
        os.replace(temporary, self.launcher)
        return StartupStatus(True, self.launcher.name)

    def disable(self) -> StartupStatus:
        if self.launcher.is_file():
            content = self.launcher.read_text(encoding="utf-8", errors="ignore")
            if MARKER not in content:
                raise PermissionError("Refusing to remove an unmanaged Startup file")
            self.launcher.unlink()
        return StartupStatus(False, self.launcher.name)

    def status(self) -> StartupStatus:
        enabled = self.launcher.is_file() and MARKER in self.launcher.read_text(encoding="utf-8", errors="ignore")
        return StartupStatus(enabled, self.launcher.name)
