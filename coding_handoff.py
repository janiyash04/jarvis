"""Hand heavy coding work to Claude (2026-10-12).

Jarvis's free models are fine for chat and quick snippets, but building
features or debugging real projects burns their quota and isn't their
strength. This tool passes the job to Claude on the user's own plan -- no API
bill:

  * Claude Code installed (`claude` on PATH): open a new terminal in the
    project folder running Claude Code with the task, so the user watches and
    approves its edits there.
  * Otherwise: put the full task on the clipboard and open Claude in the
    browser, ready to paste.

The full task is also saved to handoffs/ so nothing is lost.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HANDOFF_DIR = ROOT / "handoffs"
CLAUDE_WEB = "https://claude.ai/new"


def _resolve_folder(project_path: str) -> Path:
    raw = (project_path or "").strip().strip('"')
    if raw:
        candidate = Path(os.path.expandvars(os.path.expanduser(raw)))
        if not candidate.is_absolute():
            for base in (Path.home(), Path.home() / "Desktop", Path("C:/dev")):
                if (base / raw).is_dir():
                    return base / raw
        if candidate.is_dir():
            return candidate
    return Path.home()


def _save_task(task: str, folder: Path) -> Path:
    HANDOFF_DIR.mkdir(exist_ok=True)
    path = HANDOFF_DIR / time.strftime("task-%Y%m%d-%H%M%S.md")
    path.write_text(
        f"# Task from Jarvis\n\nProject folder: {folder}\n\n{task.strip()}\n", encoding="utf-8")
    return path


def _copy_to_clipboard(text: str) -> bool:
    try:
        subprocess.run(["clip"], input=text.encode("utf-16-le"), check=True, timeout=5,
                       creationflags=0x08000000)
        return True
    except Exception:
        return False


def claude_code_path() -> str:
    try:
        import claude_worker
        return claude_worker.executable()
    except Exception:
        return shutil.which("claude") or ""


def _team_args() -> list[str]:
    """Load Jarvis's dev team (planner, tester, reviewers) into the visible session too."""
    team = ROOT / "claude_plugins" / "jarvis-dev-team"
    return ["--plugin-dir", str(team)] if (team / ".claude-plugin" / "plugin.json").is_file() else []


def hand_off_to_claude(task: str, project_path: str = "") -> dict:
    """Give a substantial coding job to Claude (Claude Code if installed,
    otherwise Claude in the browser with the task on the clipboard).

    Args:
        task: The complete coding task, with all the details the user gave:
            what to build or fix, language, constraints, file names.
        project_path: Optional folder the work is about, e.g. "C:\\dev\\jarvis".
    """
    task = (task or "").strip()
    if len(task) < 10:
        return {"status": "needs_user", "verified": False,
                "message": "Tell me what the coding task is first."}
    folder = _resolve_folder(project_path)
    saved = _save_task(task, folder)

    exe = claude_code_path()
    if exe and os.name == "nt":
        # Only plain characters go on the command line; the task itself is in
        # the saved file, so quotes/&/| in it can't break the command.
        opener = f"Read the task in {saved} and do it. Ask me before anything risky."
        try:
            proc = subprocess.Popen(
                ["cmd", "/c", "start", "Claude Code", "cmd", "/k", exe, *_team_args(), opener],
                cwd=str(folder), creationflags=0x08000000)
            proc.wait(timeout=10)
            return {"status": "ok", "verified": True, "route": "claude_code",
                    "message": f"Claude Code is open in {folder} with the task. It's saved at {saved}."}
        except Exception as exc:
            fallback_note = f"(Claude Code didn't start: {exc}) "
    else:
        fallback_note = ""

    copied = _copy_to_clipboard(task)
    try:
        import webbrowser
        opened = webbrowser.open(CLAUDE_WEB)
    except Exception:
        opened = False
    if not opened:
        return {"status": "failed", "verified": False, "route": "browser",
                "message": f"{fallback_note}I couldn't open Claude. The task is saved at {saved}."}
    tail = " The task is on your clipboard -- paste it in." if copied else f" Copy the task from {saved}."
    return {"status": "ok", "verified": True, "route": "browser",
            "message": f"{fallback_note}Opened Claude in your browser.{tail}"}
