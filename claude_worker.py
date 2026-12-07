"""Claude Code as Jarvis's background coder (2026-11-07).

Jarvis hands coding jobs -- "learn to control Spotify", "fix the broken
Spotify skill" -- to Claude Code running headless on this PC (`claude -p`).
Claude Code researches the app, writes the skill, runs its self-test and
fixes it until it passes. Jarvis then validates the result itself and asks
the owner before using it.

Containment:
  * Claude Code runs with its working folder set to skills/apps/ and
    permission mode acceptEdits, so it can only create/edit files there;
    writes anywhere else would need an interactive approval, which a
    headless run can't give.
  * Allowed tools: read/write/edit files, web search/fetch, and running
    python (for the self-test). Nothing else.
  * The task text goes in a file, not on the command line, so quotes or &
    in it can't break the command.
  * One job at a time; a hard timeout ends a stuck job.
Needs Claude Code installed and logged in once (launchers\\INSTALL_CLAUDE_CODE).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APPS_DIR = ROOT / "skills" / "apps"
JOB_TIMEOUT = int(os.getenv("CLAUDE_JOB_TIMEOUT", "1200"))
ALLOWED_TOOLS = "Read,Write,Edit,Glob,Grep,WebSearch,WebFetch,Agent,Task,Bash(python:*),Bash(python *)"
# 2026-11-14: planner / tester / code reviewer / security reviewer, adapted from
# Everything Claude Code (MIT) -- loaded into every job with --plugin-dir.
TEAM_DIR = ROOT / "claude_plugins" / "jarvis-dev-team"
_lock = threading.Lock()
_current: dict = {}


def executable() -> str:
    found = shutil.which("claude")
    if found:
        return found
    for candidate in (Path(os.getenv("APPDATA", "")) / "npm" / "claude.cmd",
                      Path.home() / ".local" / "bin" / "claude.exe",
                      Path.home() / ".claude" / "local" / "claude.exe"):
        if candidate.is_file():
            return str(candidate)
    return ""


def available() -> bool:
    return bool(executable())


def busy() -> bool:
    return bool(_current)


def _git(folder: Path, *args: str) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=str(folder), capture_output=True, text=True, timeout=20,
                           encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def run_job(kind: str, task_text: str, *, timeout: int = JOB_TIMEOUT, cwd: Path | None = None,
            allowed_tools: str = ALLOWED_TOOLS, max_turns: int = 40) -> dict:
    """Run one headless Claude Code job. Blocking. Default folder: skills/apps."""
    exe = executable()
    if not exe:
        return {"ok": False, "message": "Claude Code isn't installed on this PC yet."}
    if not _lock.acquire(blocking=False):
        return {"ok": False, "message": f"Claude Code is already busy with: {_current.get('kind')}."}
    folder = Path(cwd) if cwd else APPS_DIR
    task_file = None
    try:
        _current.update(kind=kind, started=time.time(), folder=str(folder))
        folder.mkdir(parents=True, exist_ok=True)
        if cwd:  # project jobs: keep the task out of the user's repo
            TASKS_DIR.mkdir(parents=True, exist_ok=True)
            task_file = TASKS_DIR / f"TASK_{kind}.md"
            prompt = f"Read the task in {task_file} and do exactly what it says. Work only inside this folder."
        else:
            task_file = folder / f"TASK_{kind}.md"
            prompt = f"Read {task_file.name} in this folder and do exactly what it says."
        task_file.write_text(task_text, encoding="utf-8")
        cmd = [exe, "-p", prompt, "--output-format", "json", "--permission-mode", "acceptEdits",
               "--allowedTools", allowed_tools, "--max-turns", str(max_turns)]
        if cwd:
            cmd += ["--add-dir", str(TASKS_DIR)]
        if (TEAM_DIR / ".claude-plugin" / "plugin.json").is_file():
            cmd += ["--plugin-dir", str(TEAM_DIR)]
        started = time.time()
        proc = subprocess.Popen(cmd, cwd=str(folder), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", errors="replace",
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _current["proc"] = proc
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            return {"ok": False, "message": f"Claude Code didn't finish within {timeout // 60} minutes."}
        if _current.get("cancelled"):
            return {"ok": False, "cancelled": True, "message": "Stopped -- you cancelled the Claude Code job."}
        out = (out or "").strip()
        summary = out[-1500:]
        try:
            data = json.loads(out)
            # 2026-11-22 (live log): keeping the TAIL cut the reply mid-word, and the
            # announcement read "4 file(s) changed. p model's reach." Keep the start.
            summary = str(data.get("result") or summary)[:3000]
            if data.get("is_error"):
                return {"ok": False, "message": summary or "Claude Code reported an error."}
        except Exception:
            pass
        if proc.returncode != 0:
            return {"ok": False, "message": (err or summary or "Claude Code failed.")[-600:]}
        return {"ok": True, "message": summary, "seconds": round(time.time() - started)}
    finally:
        _current.clear()
        _lock.release()


# ------------------------------------------------------------ coding jobs for the owner (2026-11-14)
#
# "Have Claude Code add dark mode to my Valorant app" -> runs headless in that
# project's folder in the background; Jarvis tells you (voice + Telegram) what
# changed when it's done. Edits stay inside that one folder; the only commands
# it may run are tests, python, npm scripts and read-only git -- no installs,
# no deleting, no pushing.

TASKS_DIR = ROOT / "handoffs" / "claude_tasks"
CODING_TOOLS = ("Read,Write,Edit,MultiEdit,Glob,Grep,LS,WebSearch,WebFetch,TodoWrite,Agent,Task,"
                "Bash(python:*),Bash(python -m pytest:*),Bash(pytest:*),Bash(npm test:*),Bash(npm run:*),"
                "Bash(node:*),Bash(git status:*),Bash(git diff:*),Bash(git log:*)")
CODING_TIMEOUT = int(os.getenv("CLAUDE_CODING_TIMEOUT", "1800"))
_TOO_BROAD = {Path("C:/"), Path("C:/Users"), Path.home(), Path.home() / "Desktop", Path.home() / "OneDrive",
              Path.home() / "OneDrive" / "Desktop", Path.home() / "Documents", Path.home() / "Downloads"}
TEAM_STEPS = (
    "- You have a dev team (agents from the jarvis-dev-team plugin). Use them:\n"
    "  1. planner -- first, for anything bigger than a small fix: get a step-by-step plan.\n"
    "  2. tdd-guide -- write or update tests for the change and make them pass.\n"
    "  3. code-reviewer -- when the change is done; fix every CRITICAL or HIGH finding it reports.\n"
    "  4. security-reviewer -- also, if the change touches user input, files, the network, commands or keys.\n"
    "  End your summary with one line: Review: <APPROVE/WARNING/BLOCK> -- <short reason>.\n")
REVIEW_TOOLS = ("Read,Glob,Grep,LS,Agent,Task,Bash(git status:*),Bash(git diff:*),Bash(git log:*),Bash(git show:*)")
_history: list[dict] = []
_speaker = None
_active_task = ""


def set_speaker(fn) -> None:
    """main.py hands in the voice so finished jobs are announced out loud."""
    global _speaker
    _speaker = fn


def _announce(text: str) -> None:
    print(f"[claude] {text}")
    if _speaker:
        try:
            _speaker(text)
        except Exception:
            pass
    try:
        import telegram_channel
        telegram_channel.notify(text)
    except Exception:
        pass


def find_project(project: str) -> Path | None:
    """'jarvis', 'valorant app', 'C:\\dev\\site-read' -> a real folder."""
    raw = (project or "").strip().strip('"')
    if not raw:
        return None
    p = Path(os.path.expandvars(os.path.expanduser(raw)))
    if p.is_absolute():
        return p if p.is_dir() else None
    want = raw.lower().replace(" ", "").replace("-", "").replace("_", "")
    bases = [Path("C:/dev"), Path.home() / "dev", Path.home() / "Projects", Path.home() / "source" / "repos",
             Path.home() / "Desktop", Path.home() / "OneDrive" / "Desktop", Path.home() / "Documents"]
    for base in bases:
        if (base / raw).is_dir():
            return base / raw
    for base in bases:  # fuzzy: "valorant app" -> "valorant-coaching-app"
        try:
            for child in base.iterdir():
                name = child.name.lower().replace(" ", "").replace("-", "").replace("_", "")
                if child.is_dir() and (want in name or name in want) and len(name) > 2:
                    return child
        except Exception:
            continue
    return None


_SKIP_DIRS = {"node_modules", ".git", "venv", ".venv", "__pycache__", "dist", "build", ".pytest_cache",
              "handoffs", "logs", ".release", "_to_delete"}
# Files a running app rewrites on its own (Jarvis's log, databases, layout
# state) -- not changes Claude Code made. 2026-11-14: a cancelled job "changed
# 10 files" in jarvis, most of them jarvis.log / *.db / *.pyc.
_RUNTIME_SUFFIXES = {".log", ".db", ".db-wal", ".db-shm", ".sqlite", ".pyc", ".tmp", ".lock", ".wav", ".mp3"}


def _is_runtime_file(path: Path) -> bool:
    name = path.name.lower()
    return (path.suffix.lower() in _RUNTIME_SUFFIXES or name.endswith((".db-wal", ".db-shm"))
            or (name.startswith("jarvis_") and name.endswith(".json")))


def _snapshot(folder: Path) -> dict[str, tuple[float, int]]:
    """{relative path: (mtime, size)} for the project's own files."""
    snap: dict[str, tuple[float, int]] = {}
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
        for f in filenames:
            fp = Path(dirpath) / f
            if _is_runtime_file(fp):
                continue
            try:
                st = fp.stat()
                snap[str(fp.relative_to(folder))] = (st.st_mtime, st.st_size)
            except Exception:
                pass
        if len(snap) > 50000:
            break
    return snap


def _changed_files(folder: Path, before: dict[str, tuple[float, int]]) -> list[str]:
    after = _snapshot(folder)
    changed = sorted(p for p, sig in after.items() if before.get(p) != sig)
    return changed[:40]


# Coding means code. "Organize my Downloads" isn't a project -- and Claude Code
# is locked to one project folder anyway, so it could only refuse.
_PERSONAL_FILES_RE = None


def _personal_files_job(task: str) -> bool:
    import re
    global _PERSONAL_FILES_RE
    if _PERSONAL_FILES_RE is None:
        _PERSONAL_FILES_RE = re.compile(
            r"\b(organi[sz]e|clean ?up|tidy|sort|declutter|arrange)\b.*\b(downloads|desktop|documents|pictures|"
            r"photos|my (files|folders|pc|computer|drive)|this (pc|computer)|the pc|whole (pc|computer|drive))\b", re.IGNORECASE | re.DOTALL)
    return bool(_PERSONAL_FILES_RE.search(task or ""))


def _headline(message: str) -> str:
    """First real sentence of Claude Code's summary, plus its review verdict."""
    import re
    text = re.sub(r"[*_`#>]+", "", message or "").strip()
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    verdict = next((ln for ln in lines if ln.lower().startswith("review:")), "")
    body = " ".join(ln for ln in lines if not ln.lower().startswith("review:")
                    and not (len(ln.split()) <= 3 and not ln.endswith((".", "!", "?"))))  # headings
    first = re.split(r"(?<=[.!?])\s+", body, maxsplit=1)[0][:220] if body else ""
    return (first + (" " + verdict[:120] if verdict else "")).strip()


def _coding_job(task: str, folder: Path) -> None:
    started = time.time()
    before = _snapshot(folder)
    text = (f"# Coding task from Jarvis (for Yash)\n\nProject folder: {folder}\n\n{task.strip()}\n\n"
            "## How to work\n"
            "- Look around the project first; follow its existing style.\n"
            + TEAM_STEPS +
            "- Make the change, then run the project's tests if it has any and fix what you broke.\n"
            "- Don't install packages, delete files, or touch anything outside this folder. If the task needs that, "
            "stop and explain what's needed instead.\n"
            "- Finish with a short plain-English summary: what you changed, which files, and anything Yash must do.\n")
    global _active_task
    _active_task = task[:120]
    result = run_job("code_" + time.strftime("%H%M%S"), text, cwd=folder, allowed_tools=CODING_TOOLS,
                     timeout=CODING_TIMEOUT, max_turns=120)
    files = _changed_files(folder, before)
    entry = {"task": task[:200], "folder": str(folder), "ok": result["ok"], "files": files,
             "summary": result["message"][-800:], "minutes": round((time.time() - started) / 60, 1),
             "finished": time.strftime("%Y-%m-%d %H:%M")}
    _history.insert(0, entry)
    del _history[10:]
    if result.get("cancelled"):
        _announce(f"Claude Code stopped. It had changed {len(files)} file(s) in {folder.name}.")
    elif result["ok"]:
        short = _headline(result["message"])
        _announce(f"Claude Code finished in {folder.name} after {entry['minutes']} minutes. "
                  f"{len(files)} file(s) changed. {short}")
    else:
        _announce(f"Claude Code couldn't finish the job in {folder.name}: {result['message'][:250]}")


def delegate_coding(task: str, project: str = "") -> dict:
    """Have Claude Code do a coding job on its own, in the background, inside one
    project folder. Jarvis announces when it's done and what changed.

    Args:
        task: The complete coding task with every detail the user gave.
        project: The project folder or its name, e.g. "jarvis", "C:\\dev\\site-read".
    """
    task = (task or "").strip()
    if len(task) < 10:
        return {"status": "needs_user", "verified": False, "message": "What should Claude Code do?"}
    if not available():
        return {"status": "failed", "verified": False,
                "message": "Claude Code isn't installed yet. Run launchers\\INSTALL_CLAUDE_CODE once and sign in."}
    if busy():
        return {"status": "failed", "verified": False,
                "message": f"Claude Code is still working on: {_current.get('kind')} in {Path(_current.get('folder', '')).name}."}
    if _personal_files_job(task):
        return {"status": "failed", "verified": False,
                "message": "That's organizing personal files, not a coding job -- Claude Code only works inside one "
                           "code project. I can't reorganize folders like Downloads by myself yet."}
    folder = find_project(project)
    if folder is None:
        return {"status": "needs_user", "verified": False,
                "message": "Which project folder should Claude Code work in?" if not project
                else f"I couldn't find a project called {project}."}
    if folder.resolve() in {p.resolve() for p in _TOO_BROAD if p.exists()}:
        return {"status": "needs_user", "verified": False,
                "message": f"{folder} is too broad. Point me at the project's own folder."}
    threading.Thread(target=_coding_job, args=(task, folder), name="claude-coding", daemon=True).start()
    return {"status": "ok", "verified": True, "background": True,
            "message": f"Claude Code is on it in {folder.name}. I'll tell you when it's done."}


_login = {"checked": False, "ok": False, "detail": ""}


def check_login(timeout: int = 90) -> dict:
    """One tiny real request ('reply OK') to prove Claude Code is installed AND signed in."""
    exe = executable()
    if not exe:
        _login.update(checked=True, ok=False, detail="not installed")
        return dict(_login)
    try:
        r = subprocess.run([exe, "-p", "Reply with just the word OK.", "--output-format", "json", "--max-turns", "1"],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=timeout, encoding="utf-8",
                           errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        data = {}
        try:
            data = json.loads((r.stdout or "").strip())
        except Exception:
            pass
        ok = r.returncode == 0 and not data.get("is_error") and "ok" in str(data.get("result", "")).lower()
        detail = str(data.get("result") or r.stderr or r.stdout or "")[:200].strip()
        _login.update(checked=True, ok=ok, detail=detail)
    except Exception as exc:
        _login.update(checked=True, ok=False, detail=str(exc)[:200])
    print(f"[claude] sign-in check: {'OK' if _login['ok'] else 'FAILED'} -- {_login['detail']}")
    return dict(_login)


def _review_job(folder: Path, focus: str) -> None:
    global _active_task
    _active_task = "review" + (f": {focus[:80]}" if focus else "")
    text = (f"# Code review for Yash\n\nProject folder: {folder}\n"
            + (f"Focus: {focus}\n" if focus else "") +
            "\nReview the recent changes in this project. Do NOT edit any files.\n"
            "1. Find what changed: `git status`, `git diff`, `git log --oneline -5` (if it isn't a git repo, review "
            "the files modified most recently).\n"
            "2. Run the code-reviewer agent on those changes, and the security-reviewer agent too.\n"
            "3. Reply with: a one-line verdict first (Review: APPROVE / WARNING / BLOCK), then the findings by "
            "severity with file:line and the fix, in plain English. No findings is a fine answer.\n")
    started = time.time()
    result = run_job("review_" + time.strftime("%H%M%S"), text, cwd=folder, allowed_tools=REVIEW_TOOLS,
                     timeout=CODING_TIMEOUT, max_turns=60)
    report_dir = ROOT / "handoffs" / "reviews"
    report_dir.mkdir(parents=True, exist_ok=True)
    report = report_dir / f"{folder.name}-{time.strftime('%Y%m%d-%H%M')}.md"
    report.write_text(f"# Review of {folder}\n\n{result['message']}\n", encoding="utf-8")
    entry = {"task": _active_task, "folder": str(folder), "ok": result["ok"], "files": [],
             "summary": result["message"][-800:], "minutes": round((time.time() - started) / 60, 1),
             "finished": time.strftime("%Y-%m-%d %H:%M"), "report": str(report)}
    _history.insert(0, entry)
    del _history[10:]
    if not result["ok"]:
        _announce(f"The review of {folder.name} didn't finish: {result['message'][:200]}")
        return
    first = next((ln.strip() for ln in result["message"].splitlines() if "review:" in ln.lower()),
                 result["message"].strip().splitlines()[0] if result["message"].strip() else "Done.")
    _announce(f"Claude Code reviewed {folder.name}. {first[:200]} Full report: handoffs\\reviews\\{report.name}")


def review_code(project: str = "", focus: str = "") -> dict:
    """Have Claude Code's reviewers (code + security) check a project's recent
    changes. Read-only: nothing is edited. Jarvis announces the verdict.

    Args:
        project: The project folder or its name, e.g. "jarvis".
        focus: Optional: what to look at especially, e.g. "the new game mode".
    """
    if not available():
        return {"status": "failed", "verified": False, "message": "Claude Code isn't installed yet."}
    if busy():
        return {"status": "failed", "verified": False, "message": "Claude Code is busy with another job."}
    folder = find_project(project or "jarvis")
    if folder is None:
        return {"status": "needs_user", "verified": False, "message": f"I couldn't find a project called {project}."}
    if folder.resolve() in {p.resolve() for p in _TOO_BROAD if p.exists()}:
        return {"status": "needs_user", "verified": False, "message": f"{folder} is too broad to review."}
    threading.Thread(target=_review_job, args=(folder, (focus or "").strip()), name="claude-review", daemon=True).start()
    return {"status": "ok", "verified": True, "background": True,
            "message": f"Claude Code is reviewing {folder.name}. I'll tell you the verdict."}


def coding_status() -> dict:
    """What Claude Code is doing right now, and the last jobs it finished."""
    if not available():
        return {"status": "ok", "installed": False, "message": "Claude Code isn't installed on this PC yet."}
    lines = []
    if _login["checked"] and not _login["ok"]:
        lines.append("Claude Code isn't signed in (run 'claude' once and log in).")
    if _current:
        mins = round((time.time() - _current.get("started", time.time())) / 60, 1)
        what = _active_task if str(_current.get("kind", "")).startswith("code_") else _current.get("kind")
        lines.append(f"Working on \"{what}\" in {Path(_current.get('folder', '')).name} for {mins} min.")
    else:
        lines.append("Claude Code is idle.")
    for h in _history[:3]:
        lines.append(f"{h['finished']}: {'done' if h['ok'] else 'failed'} in {Path(h['folder']).name} "
                     f"({len(h['files'])} files) -- {h['task'][:80]}")
    return {"status": "ok", "installed": True, "busy": bool(_current), "history": _history[:5],
            "message": " ".join(lines)}


def cancel_coding() -> dict:
    """Stop the Claude Code job that's running."""
    proc = _current.get("proc")
    if not proc:
        return {"status": "ok", "message": "Claude Code isn't running anything."}
    _current["cancelled"] = True
    try:
        proc.kill()
    except Exception:
        pass
    return {"status": "ok", "verified": True, "message": "Stopped Claude Code."}
