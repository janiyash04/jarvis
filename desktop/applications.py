"""Application alias resolution and verified launch orchestration."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Mapping, Protocol
import re
import shutil
import time
import os

from core import VerificationResult, VerificationStatus

from .models import (
    ApplicationLaunchResult,
    ApplicationRecord,
    DesktopResult,
    new_action_id,
)


_DEFAULT_APPS = (
    ApplicationRecord("notepad", "Notepad", ("notepad", "notes", "text editor"), launch_command=("notepad.exe",)),
    ApplicationRecord("calculator", "Calculator", ("calculator", "calc"), launch_command=("calc.exe",)),
    ApplicationRecord("paint", "Paint", ("paint", "mspaint"), launch_command=("mspaint.exe",)),
    ApplicationRecord("explorer", "File Explorer", ("file explorer", "explorer", "files"), launch_command=("explorer.exe",)),
    ApplicationRecord("vscode", "Visual Studio Code", ("visual studio code", "vs code", "vscode", "code"), launch_command=("code",)),
    ApplicationRecord("terminal", "Windows Terminal", ("terminal", "windows terminal"), launch_command=("wt.exe",)),
    ApplicationRecord("powershell", "PowerShell", ("powershell",), launch_command=("powershell.exe",)),
    ApplicationRecord("command_prompt", "Command Prompt", ("command prompt", "cmd"), launch_command=("cmd.exe",)),
    ApplicationRecord("task_manager", "Task Manager", ("task manager",), launch_command=("taskmgr.exe",)),
    ApplicationRecord("chrome", "Google Chrome", ("chrome", "google chrome"), launch_command=("chrome.exe",)),
    ApplicationRecord("edge", "Microsoft Edge", ("edge", "microsoft edge"), launch_command=("msedge.exe",)),
)


def _key(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower().replace("_", " ").replace("-", " "))


class ApplicationResolver:
    def __init__(
        self,
        records: tuple[ApplicationRecord, ...] | None = None,
        *,
        aliases: Mapping[str, str | tuple[str, ...]] | None = None,
    ) -> None:
        configured = list(records or _DEFAULT_APPS)
        for alias, command in (aliases or {}).items():
            launch = (command,) if isinstance(command, str) else tuple(command)
            configured.append(
                ApplicationRecord(
                    app_id=f"configured_{_key(alias).replace(' ', '_')}",
                    display_name=alias,
                    aliases=(alias,),
                    launch_command=launch,
                    preferred=True,
                )
            )
        self._records = tuple(configured)
        self._aliases = {
            _key(alias): record
            for record in self._records
            for alias in (record.display_name, record.app_id, *record.aliases)
        }

    @staticmethod
    def _discover_executable(name: str) -> str | None:
        located = shutil.which(name)
        if located:
            return str(Path(located).resolve())
        if os.name != "nt":
            return None
        try:
            import winreg

            subkey = rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{name}"
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        value, _ = winreg.QueryValueEx(key, None)
                        path = Path(str(value).strip('"')).expanduser()
                        if path.exists():
                            return str(path.resolve())
                except OSError:
                    continue
        except Exception:
            pass
        return None

    def _resolved_record(self, record: ApplicationRecord) -> ApplicationRecord:
        command = record.launch_command
        if not command:
            return record
        first = command[0]
        if Path(first).is_absolute():
            return record
        discovered = self._discover_executable(first)
        if discovered is None:
            return record
        return replace(
            record,
            executable_path=discovered,
            launch_command=(discovered, *command[1:]),
        )

    def resolve(self, requested: str) -> ApplicationRecord | None:
        if not requested or not requested.strip():
            return None
        expanded = Path(requested.strip()).expanduser()
        if expanded.exists():
            resolved = expanded.resolve()
            direct_executable = resolved.is_file() and resolved.suffix.lower() in {".exe", ".com"}
            return ApplicationRecord(
                app_id=f"path_{abs(hash(str(resolved)))}",
                display_name=resolved.name or str(resolved),
                aliases=(requested,),
                executable_path=str(resolved) if direct_executable else None,
                launch_command=(str(resolved),),
                metadata={
                    "path_target": not direct_executable,
                    "is_directory": resolved.is_dir(),
                },
            )
        record = self._aliases.get(_key(requested))
        if record is not None:
            return self._resolved_record(record)
        executable = shutil.which(requested.strip())
        if executable:
            path = str(Path(executable).resolve())
            return ApplicationRecord(
                app_id=f"path_exec_{abs(hash(path))}",
                display_name=Path(path).stem,
                aliases=(requested,),
                executable_path=path,
                launch_command=(path,),
            )
        return None


class ApplicationBackend(Protocol):
    def launch(self, record: ApplicationRecord) -> int | None: ...


class ApplicationManager:
    def __init__(self, resolver: ApplicationResolver, backend: ApplicationBackend, windows) -> None:
        self.resolver = resolver
        self.backend = backend
        self.windows = windows

    def open(self, requested: str, *, timeout: float = 5.0) -> DesktopResult:
        action_id = new_action_id()
        started = time.monotonic()
        record = self.resolver.resolve(requested)
        if record is None:
            return DesktopResult.failed(
                action_id,
                f"I couldn't resolve the application '{requested}'.",
                error_code="APP_NOT_FOUND",
            )
        try:
            pid = self.backend.launch(record)
        except Exception as exc:
            return DesktopResult.failed(
                action_id,
                f"Couldn't open {record.display_name}.",
                error_code="APP_LAUNCH_FAILED",
                error_details=str(exc),
            )

        window = self.windows.wait_for_process_window(pid, timeout=timeout) if pid else None
        launch = ApplicationLaunchResult(
            requested_name=requested,
            resolved_name=record.display_name,
            executable_path=record.executable_path,
            process_id=pid,
            window_handle=window.handle if window else None,
            window_title=window.title if window else None,
            process_started=pid is not None or bool(record.metadata.get("path_target")),
            window_detected=window is not None,
            window_visible=bool(window and window.visible),
        )
        data = {
            "requested_name": launch.requested_name,
            "resolved_name": launch.resolved_name,
            "executable_path": launch.executable_path,
            "process_id": launch.process_id,
            "window_handle": launch.window_handle,
            "window_title": launch.window_title,
            "process_started": launch.process_started,
            "window_detected": launch.window_detected,
            "window_visible": launch.window_visible,
        }
        duration = (time.monotonic() - started) * 1000
        if window is not None and window.visible:
            verification = VerificationResult(
                VerificationStatus.VERIFIED,
                True,
                "A visible application window was detected.",
                {"process_id": pid, "window_handle": window.handle},
            )
            return DesktopResult.success(
                action_id,
                f"Opened {record.display_name} and verified its window.",
                data=data,
                verification=verification,
                duration_ms=duration,
            )
        verification = VerificationResult(
            VerificationStatus.INCONCLUSIVE,
            False,
            "The launch was requested, but no visible window was observed yet.",
            {"process_id": pid},
            confidence=0.5,
        )
        return DesktopResult.partial(
            action_id,
            f"Started {record.display_name}, but I couldn't confirm a visible window yet.",
            data=data,
            verification=verification,
            error_code="APP_WINDOW_NOT_FOUND",
            duration_ms=duration,
        )
