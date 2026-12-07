"""Find ANY installed app by name -- Start-menu shortcuts and Store apps.

2026-10-30 (user: "i asked to open chatgpt, can't even do that"): the resolver
only knew eleven built-in apps plus whatever is on PATH, so ChatGPT, Spotify,
Discord, Valorant... all came back "couldn't resolve". Windows already keeps a
list of everything the user can launch -- the Start menu. This reads it:

  * .lnk shortcuts in both Start Menu folders (classic desktop apps)
  * Get-StartApps (PowerShell) for Store / MSIX apps such as ChatGPT,
    launched through shell:AppsFolder\\<AppID>

Results are cached for 10 minutes. If nothing installed matches, a small map
of well-known web apps (chatgpt.com, youtube.com, ...) opens in the browser
instead of failing. Everything degrades to "not found" on any error.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

_CACHE_SECONDS = 600
_lock = threading.Lock()
_cache: tuple[float, dict[str, tuple[str, str]]] | None = None  # norm name -> (display, target)

# Web apps people say "open X" about. Used only when X isn't installed.
WEB_APPS = {
    "chatgpt": "https://chatgpt.com", "chat gpt": "https://chatgpt.com", "openai": "https://chatgpt.com",
    "claude": "https://claude.ai", "gemini": "https://gemini.google.com",
    "youtube": "https://www.youtube.com", "yt": "https://www.youtube.com",
    "gmail": "https://mail.google.com", "google mail": "https://mail.google.com",
    "google calendar": "https://calendar.google.com", "calendar": "https://calendar.google.com",
    "google drive": "https://drive.google.com", "drive": "https://drive.google.com",
    "google docs": "https://docs.google.com", "docs": "https://docs.google.com",
    "google sheets": "https://sheets.google.com", "sheets": "https://sheets.google.com",
    "google": "https://www.google.com", "github": "https://github.com",
    "netflix": "https://www.netflix.com", "instagram": "https://www.instagram.com",
    "twitter": "https://x.com", "x": "https://x.com", "reddit": "https://www.reddit.com",
    "linkedin": "https://www.linkedin.com", "whatsapp": "https://web.whatsapp.com",
    "spotify": "https://open.spotify.com", "discord": "https://discord.com/app",
    "twitch": "https://www.twitch.tv", "amazon": "https://www.amazon.com",
    "canvas": "https://lewisu.instructure.com", "blackboard": "https://blackboard.lewisu.edu",
    "outlook": "https://outlook.office.com", "teams": "https://teams.microsoft.com",
    "notion": "https://www.notion.so", "figma": "https://www.figma.com",
    "tracker": "https://tracker.gg/valorant",
}

_SKIP = re.compile(r"\b(uninstall|readme|help|manual|documentation|release notes|website|license|"
                   r"support|changelog|configure|settings for|repair)\b", re.I)


def _norm(name: str) -> str:
    name = (name or "").lower().replace("&", " and ")
    name = re.sub(r"\.(lnk|exe|url)$", "", name)
    name = re.sub(r"[^\w\s+#]", " ", name)
    name = re.sub(r"\b(app|application|the|desktop|for windows|windows)\b", " ", name)
    return re.sub(r"\s+", " ", name).strip()


def _start_menu_shortcuts() -> dict[str, tuple[str, str]]:
    found: dict[str, tuple[str, str]] = {}
    roots = [os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
             os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu\Programs")]
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for path in Path(root).rglob("*"):
            if path.suffix.lower() not in (".lnk", ".url") or _SKIP.search(path.stem):
                continue
            key = _norm(path.stem)
            if key and key not in found:
                found[key] = (path.stem, str(path))
    return found


def _store_apps() -> dict[str, tuple[str, str]]:
    if os.name != "nt":
        return {}
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=20,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        rows = json.loads(out or "[]")
    except Exception:
        return {}
    if isinstance(rows, dict):
        rows = [rows]
    found: dict[str, tuple[str, str]] = {}
    for row in rows:
        name, app_id = str(row.get("Name") or ""), str(row.get("AppID") or "")
        if not name or not app_id or _SKIP.search(name):
            continue
        key = _norm(name)
        if key and key not in found:
            found[key] = (name, "shell:AppsFolder\\" + app_id)
    return found


def catalog(refresh: bool = False) -> dict[str, tuple[str, str]]:
    global _cache
    with _lock:
        if not refresh and _cache and time.time() - _cache[0] < _CACHE_SECONDS:
            return _cache[1]
    apps = _store_apps()            # Store apps first: Get-StartApps also lists
    for key, value in _start_menu_shortcuts().items():  # desktop apps; .lnk paths
        apps.setdefault(key, value)                      # are only a fallback
    with _lock:
        _cache = (time.time(), apps)
    return apps


def warm_up() -> None:
    threading.Thread(target=catalog, daemon=True).start()


def find(requested: str) -> tuple[str, str] | None:
    """(display name, launch target) for the best-matching installed app."""
    want = _norm(requested)
    if not want:
        return None
    apps = catalog()
    if want in apps:
        return apps[want]
    # "spotify" -> "spotify music"; "vs code" handled by built-ins already.
    starts = sorted((k for k in apps if k.startswith(want + " ") or k.split(" ")[0] == want), key=len)
    if starts:
        return apps[starts[0]]
    words = [k for k in apps if re.search(rf"\b{re.escape(want)}\b", k)]
    if words:
        return apps[min(words, key=len)]
    close = difflib.get_close_matches(want, list(apps), n=1, cutoff=0.82)
    if close:
        return apps[close[0]]
    # A phrase that NAMES an installed app ("a new task on claude").
    named = [k for k in apps if len(k) >= 4 and re.search(rf"\b{re.escape(k)}\b", want)]
    return apps[max(named, key=len)] if named else None


def web_fallback(requested: str) -> tuple[str, str] | None:
    key = _norm(requested)
    url = WEB_APPS.get(key) or WEB_APPS.get((requested or "").lower().strip())
    if url:
        return (requested.strip().title() if len(requested) > 3 else requested.upper(), url)
    if re.fullmatch(r"[\w-]+(\.[\w-]+)+(/\S*)?", (requested or "").strip()):
        target = requested.strip()
        return (target, target if target.startswith("http") else "https://" + target)
    return None
