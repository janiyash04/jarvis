"""Skills for controlling apps, written and repaired by Claude Code (2026-11-07).

    "Jarvis, learn how to control Spotify"
      -> app_skill.learn: Claude Code (background) researches Spotify, writes
         skills/apps/spotify.py, and makes its self-test pass
      -> Jarvis validates it in a separate process
      -> status "pending": Jarvis asks the owner "Want me to use it?"
      -> app_skill.approve -> "active": used for real, fast.

    A skill that fails twice in a row is switched OFF ("broken"), Jarvis
    falls back to normal screen control, and Claude Code is asked to fix it
    (with the error). A fixed skill comes back as "pending" -- it is never
    re-enabled without the owner's yes.

Skill file contract (Claude Code is told this):
    APP = "Spotify"
    ACTIONS = {"play": "Resume playback", "search": "Search; params: query"}
    RISKY = {"delete_playlist"}            # actions that always ask first
    def run(action: str, **params) -> dict  # {"ok": bool, "message": str}
    def self_test() -> dict                 # checks only -- never acts
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import claude_worker

APPS_DIR = claude_worker.APPS_DIR
REGISTRY = APPS_DIR / "registry.json"
RUN_TIMEOUT = 60
FAILS_BEFORE_REPAIR = 2
_RISKY_WORDS = re.compile(r"\b(send|delete|remove|buy|purchase|pay|post|publish|submit|erase|format|uninstall)\b", re.I)
_lock = threading.Lock()


def _slug(app: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (app or "").lower()).strip("_")[:40]


def _load() -> dict:
    try:
        return json.loads(REGISTRY.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save(reg: dict) -> None:
    APPS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = REGISTRY.with_suffix(".tmp")
    tmp.write_text(json.dumps(reg, indent=2), encoding="utf-8")
    tmp.replace(REGISTRY)


def _update(slug: str, **fields) -> dict:
    with _lock:
        reg = _load()
        entry = reg.setdefault(slug, {})
        entry.update(fields)
        _save(reg)
        return entry


def _notify(text: str) -> None:
    print(f"[app_skills] {text}")
    try:
        import telegram_channel
        telegram_channel.notify(text)
    except Exception:
        pass


# ------------------------------------------------------------ sandboxed calls

_RUNNER = r"""
import importlib.util, json, sys
spec = importlib.util.spec_from_file_location("skill", sys.argv[1])
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
mode = sys.argv[2]
if mode == "inspect":
    out = {"app": getattr(mod, "APP", ""), "actions": dict(getattr(mod, "ACTIONS", {})),
           "risky": sorted(getattr(mod, "RISKY", set())), "test": mod.self_test()}
else:
    params = json.loads(sys.argv[4] or "{}")
    out = mod.run(sys.argv[3], **params)
print("@@RESULT@@" + json.dumps(out, default=str))
"""


def _call(path: Path, mode: str, action: str = "", params: dict | None = None, timeout: int = RUN_TIMEOUT) -> dict:
    """Run the skill in a separate Python process (a crash or hang can't take
    Jarvis down)."""
    try:
        proc = subprocess.run([sys.executable, "-c", _RUNNER, str(path), mode, action, json.dumps(params or {})],
                              capture_output=True, text=True, timeout=timeout, cwd=str(APPS_DIR),
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return {"ok": False, "message": f"the skill took longer than {timeout}s"}
    marker = proc.stdout.rfind("@@RESULT@@")
    if marker < 0:
        return {"ok": False, "message": (proc.stderr or proc.stdout or "no result")[-800:]}
    try:
        out = json.loads(proc.stdout[marker + len("@@RESULT@@"):].strip())
    except Exception as exc:
        return {"ok": False, "message": f"unreadable result: {exc}"}
    return out if isinstance(out, dict) else {"ok": False, "message": f"bad result: {out!r}"}


def validate(slug: str) -> dict:
    """Jarvis's own check of a skill Claude Code wrote."""
    path = APPS_DIR / f"{slug}.py"
    if not path.is_file():
        return {"ok": False, "message": f"{path.name} wasn't written."}
    info = _call(path, "inspect")
    if "actions" not in info:
        return {"ok": False, "message": f"the skill doesn't load: {info.get('message', '')[:300]}"}
    if not info["actions"]:
        return {"ok": False, "message": "the skill has no ACTIONS."}
    test = info.get("test") or {}
    if not test.get("ok"):
        return {"ok": False, "message": f"its self-test failed: {str(test.get('message'))[:300]}"}
    return {"ok": True, "actions": info["actions"], "risky": info.get("risky", []), "app": info.get("app")}


# ------------------------------------------------------------ Claude Code jobs

_CONTRACT = """
Write ONE file: {slug}.py in this folder (and optionally test helpers in this folder). Contract:
    APP = "{app}"
    ACTIONS = {{"action_name": "what it does; params: ..."}}   # small, useful, reliable set
    RISKY = {{...}}            # names of actions that send/delete/buy/post -- these always ask the owner
    def run(action: str, **params) -> dict:   # return {{"ok": bool, "message": str}}; never raise
    def self_test() -> dict:  # ONLY harmless checks (imports, app installed?, paths/URIs well-formed).
                              # It must NEVER perform a real action. Return {{"ok": bool, "message": str}}
Rules:
- Windows 11, Python 3.12, standard library first; pywin32/comtypes/pyautogui/requests are available.
- Prefer the most reliable control method: official URI schemes / command-line flags / keyboard
  shortcuts / Windows UI Automation by element name. Avoid hard-coded screen coordinates.
- run() must VERIFY its effect where possible (window title, UI element state) and report honestly.
- Never type passwords, never store credentials, never touch files outside this folder.
- Run `python -c "import {slug}; print({slug}.self_test())"` and fix until it prints ok True.
- Finish with a 2-line summary of what the skill can do.
"""


def _learn_job(app: str, abilities: str) -> None:
    slug = _slug(app)
    task = (f"# Learn to control {app}\n\nThe owner wants Jarvis to control {app}"
            + (f", especially: {abilities}" if abilities else "") + ".\n"
            "Research how this app can be automated on Windows (search the web if needed), then build the skill.\n"
            + _CONTRACT.format(slug=slug, app=app))
    result = claude_worker.run_job(f"learn_{slug}", task)
    if not result["ok"]:
        _update(slug, app=app, status="failed_to_learn", note=result["message"][:300])
        _notify(f"I couldn't learn {app}: {result['message'][:300]}")
        return
    check = validate(slug)
    if not check["ok"]:
        _update(slug, app=app, status="failed_to_learn", note=check["message"])
        _notify(f"Claude Code wrote a {app} skill, but my own check failed ({check['message']}). Not using it.")
        return
    _update(slug, app=app, status="pending", actions=check["actions"], risky=check["risky"],
            failures=0, learned=time.strftime("%Y-%m-%d %H:%M"))
    _notify(f"I learned how to control {app}: {', '.join(check['actions'])}. "
            f"Want me to start using it? Say \"approve the {app} skill\".")


def _repair_job(slug: str, error: str) -> None:
    entry = _load().get(slug, {})
    app = entry.get("app", slug)
    task = (f"# Fix the {app} skill\n\n{slug}.py stopped working. Last errors:\n{error}\n\n"
            "Find the cause (the app may have changed), fix it, keep the same contract and action names.\n"
            + _CONTRACT.format(slug=slug, app=app))
    result = claude_worker.run_job(f"fix_{slug}", task)
    check = validate(slug) if result["ok"] else {"ok": False, "message": result["message"]}
    if not check["ok"]:
        _update(slug, status="broken", note=f"repair failed: {check['message'][:200]}")
        _notify(f"Claude Code couldn't fix the {app} skill yet ({check['message'][:200]}). I'll keep using screen control.")
        return
    _update(slug, status="pending", actions=check["actions"], risky=check["risky"], failures=0,
            note="repaired " + time.strftime("%Y-%m-%d %H:%M"))
    _notify(f"Claude Code fixed the {app} skill. Turn it back on? Say \"approve the {app} skill\".")


# ------------------------------------------------------------ tools

def learn_app(app: str, abilities: str = "") -> dict:
    """Learn to control an app Jarvis doesn't know yet: Claude Code researches
    it and writes a tested skill in the background, then the owner approves it.

    Args:
        app: The app's name, e.g. "Spotify".
        abilities: Optional, what the owner wants it to do (e.g. "play playlists, search").
    """
    app = (app or "").strip()
    if not app:
        return {"status": "needs_user", "message": "Which app should I learn?"}
    if not claude_worker.available():
        return {"status": "failed", "message": "Claude Code isn't installed on this PC yet, so I can't learn new apps."}
    if claude_worker.busy():
        return {"status": "failed", "message": "Claude Code is busy with another job; try again in a few minutes."}
    _update(_slug(app), app=app, status="learning", requested=time.strftime("%Y-%m-%d %H:%M"))
    threading.Thread(target=_learn_job, args=(app, abilities), daemon=True, name=f"learn-{_slug(app)}").start()
    return {"status": "ok", "message": f"Claude Code is learning {app} in the background. I'll tell you when it's ready."}


def approve_skill(app: str) -> dict:
    """Switch on a skill Jarvis learned or Claude Code repaired, after the owner says yes.

    Args:
        app: The app's name.
    """
    slug = _slug(app)
    entry = _load().get(slug)
    if not entry or entry.get("status") not in ("pending", "disabled"):
        return {"status": "failed", "message": f"There's no {app} skill waiting for approval."}
    check = validate(slug)
    if not check["ok"]:
        return {"status": "failed", "message": f"The {app} skill failed its check just now: {check['message']}"}
    _update(slug, status="active", failures=0, approved=time.strftime("%Y-%m-%d %H:%M"))
    return {"status": "ok", "verified": True, "message": f"The {app} skill is on: {', '.join(check['actions'])}."}


def list_app_skills() -> dict:
    """List the app skills Jarvis has, and their status (active, pending approval, broken)."""
    reg = _load()
    if not reg:
        return {"status": "ok", "message": "I haven't learned any app skills yet."}
    lines = [f"{e.get('app', k)}: {e.get('status')}" + (f" ({', '.join(e.get('actions', {}))})" if e.get("actions") else "")
             for k, e in sorted(reg.items())]
    return {"status": "ok", "message": "; ".join(lines), "skills": reg}


def run_app_skill(app: str, action: str, params: str = "{}") -> dict:
    """Do something in an app using a learned skill (fast and reliable).
    Check list_app_skills for what's available. If there's no active skill,
    use computer.operate instead.

    Args:
        app: The app's name, e.g. "Spotify".
        action: One of the skill's ACTIONS, e.g. "play".
        params: JSON object of parameters, e.g. {"query": "lofi"}.
    """
    slug = _slug(app)
    entry = _load().get(slug)
    if not entry or entry.get("status") != "active":
        state = entry.get("status") if entry else "not learned"
        return {"status": "failed", "verified": False,
                "message": f"No active {app} skill ({state}). Use computer.operate for this instead."}
    if action not in (entry.get("actions") or {}):
        return {"status": "failed", "verified": False,
                "message": f"The {app} skill can't '{action}'. It can: {', '.join(entry.get('actions', {}))}."}
    try:
        parsed = json.loads(params) if isinstance(params, str) and params.strip() else (params or {})
    except Exception:
        return {"status": "failed", "verified": False, "message": "params must be a JSON object."}
    if action in set(entry.get("risky") or []) or _RISKY_WORDS.search(action):
        import voice
        if not voice.confirm(f"Use the {app} skill to {action.replace('_', ' ')}?"):
            return {"status": "denied", "verified": False, "message": "Okay, I didn't."}
    out = _call(APPS_DIR / f"{slug}.py", "run", action, parsed)
    if out.get("ok"):
        _update(slug, failures=0, last_used=time.strftime("%Y-%m-%d %H:%M"))
        return {"status": "ok", "verified": True, "message": str(out.get("message", "Done."))[:500]}
    failures = int(entry.get("failures", 0)) + 1
    error = str(out.get("message", ""))[:500]
    errors = (entry.get("errors") or [])[-4:] + [f"{action}({parsed}): {error}"]
    if failures >= FAILS_BEFORE_REPAIR:
        _update(slug, status="broken", failures=failures, errors=errors)
        if claude_worker.available() and not claude_worker.busy():
            threading.Thread(target=_repair_job, args=(slug, "\n".join(errors)), daemon=True).start()
            note = " I've switched it off and asked Claude Code to fix it."
        else:
            note = " I've switched it off; Claude Code isn't available to fix it right now."
        return {"status": "failed", "verified": False,
                "message": f"The {app} skill failed again ({error}).{note} Use computer.operate meanwhile."}
    _update(slug, failures=failures, errors=errors)
    return {"status": "failed", "verified": False, "message": f"The {app} skill failed: {error}"}
