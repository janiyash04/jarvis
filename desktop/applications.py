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
    # 2026-10-12 (eval): "open Settings" couldn't be resolved at all.
    ApplicationRecord("settings", "Settings", ("settings", "windows settings", "system settings", "pc settings"),
                      launch_command=("ms-settings:",), metadata={"path_target": True}),
)

_URI_RE = re.compile(r"^(ms-settings|ms-[a-z-]+|mailto|https?):", re.IGNORECASE)


def _key(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip().lower().replace("_", " ").replace("-", " "))


class ApplicationResolver:
    def __init__(
        self,
        records: tuple[ApplicationRecord, ...] | None = None,
        *,
        aliases: Mapping[str, str | tuple[str, ...]] | None = None,
    ) -> None:
        # Real Start-menu discovery only with the real app list; tests that
        # pass their own records stay hermetic.
        self.discover_installed = records is None and os.name == "nt"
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
        if Path(first).is_absolute() or record.metadata.get("path_target"):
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
        if _URI_RE.match(requested.strip()):
            uri = requested.strip()
            display = "Settings" if uri.lower().startswith("ms-settings:") else uri
            return ApplicationRecord(f"uri_{abs(hash(uri))}", display, (uri,),
                                     launch_command=(uri,), metadata={"path_target": True})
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
        # 2026-11-01 (live log): the model passed whole phrases such as
        # "new tab on chrome right now" -- find a known app NAMED inside it.
        key = _key(requested)
        if len(key.split()) > 1:
            for alias in sorted(self._aliases, key=len, reverse=True):
                if len(alias) >= 3 and re.search(rf"\b{re.escape(alias)}\b", key):
                    return self._resolved_record(self._aliases[alias])
        # 2026-10-30: anything else installed (Start menu + Store apps), then
        # the website for well-known web apps -- "open chatgpt" used to fail.
        if self.discover_installed:
            try:
                from . import installed_apps
                hit = installed_apps.find(requested)
                if hit is not None:
                    display, target = hit
                    return ApplicationRecord(
                        app_id=f"installed_{_key(display).replace(' ', '_')}",
                        display_name=display, aliases=(requested,),
                        launch_command=(target,),
                        metadata={"path_target": True, "source": "start_menu"},
                    )
                web = installed_apps.web_fallback(requested)
                if web is not None:
                    display, url = web
                    return ApplicationRecord(
                        app_id=f"web_{_key(display).replace(' ', '_')}",
                        display_name=display, aliases=(requested,),
                        launch_command=(url,),
                        metadata={"path_target": True, "source": "web", "url": url},
                    )
            except Exception:
                pass
        return None


class ApplicationBackend(Protocol):
    def launch(self, record: ApplicationRecord) -> int | None: ...


class ApplicationManager:
    def __init__(self, resolver: ApplicationResolver, backend: ApplicationBackend, windows) -> None:
        self.resolver = resolver
        self.backend = backend
        self.windows = windows

    # 2026-10-11 (eval-verified): on Windows 11, notepad.exe / calc.exe are
    # stubs that hand off to the Store app and exit, so the launched PID never
    # owns a window. Every open was reported "partial", the model retried, and
    # four Notepads opened. Fall back to a new (or newly focused) window whose
    # title names the app.
    def _window_handles(self) -> set[int]:
        try:
            return {w.handle for w in self.windows.list_windows()}
        except Exception:
            return set()

    @staticmethod
    def _name_tokens(record: ApplicationRecord, requested: str) -> list[str]:
        tokens = []
        for raw in (record.display_name, requested):
            name = str(raw or "").lower().strip()
            if name.endswith(".exe"):
                name = name[:-4]
            name = name.replace("\\", "/").rsplit("/", 1)[-1]
            if len(name) >= 3:
                tokens.append(name)
        return tokens

    def _title_match(self, window, tokens) -> bool:
        title = (getattr(window, "title", "") or "").lower()
        if not title or title.strip() == "jarvis":
            return False
        return any(t in title or (len(t) >= 4 and t[:4] in title.split(" - ")[-1]) for t in tokens)

    def _wait_for_window(self, record, requested, pid, before, timeout):
        deadline = time.monotonic() + max(0.0, timeout)
        tokens = self._name_tokens(record, requested)
        poll = getattr(self.windows, "poll_interval", 0.1)
        started = time.monotonic()
        while True:
            if pid:
                try:
                    window = self.windows.find_for_process(pid)
                except Exception:
                    window = None
                if window is not None:
                    return window
            try:
                current = list(self.windows.list_windows())
            except Exception:
                current = []
            fresh = [w for w in current if w.handle not in before and self._title_match(w, tokens)]
            if fresh:
                return fresh[0]
            # Store apps that reuse an existing window (Notepad opens a tab).
            if time.monotonic() - started >= 1.0:
                try:
                    active = self.windows.get_active_window()
                except Exception:
                    active = None
                if active is not None and getattr(active, "visible", True) and self._title_match(active, tokens):
                    return active
            if time.monotonic() >= deadline:
                return None
            time.sleep(max(0.01, min(poll, deadline - time.monotonic())))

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
        before = self._window_handles()
        try:
            pid = self.backend.launch(record)
        except Exception as exc:
            return DesktopResult.failed(
                action_id,
                f"Couldn't open {record.display_name}.",
                error_code="APP_LAUNCH_FAILED",
                error_details=str(exc),
            )

        window = self._wait_for_window(record, requested, pid, before, timeout)
        focused = False
        if window is not None:
            # Bring it to the front: an already-running app's window may be
            # behind everything else, and "open X" means "show me X".
            try:
                focused = bool(self.windows.focus_and_verify(window.handle, timeout=1.0).verified)
            except Exception:
                focused = False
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
            "window_in_front": focused,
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
