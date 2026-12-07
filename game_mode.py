"""Game mode: get out of the way while you play (2026-11-07).

When a game is running (a known game process, or any app full-screen for a
while), Jarvis automatically:
  * frees the AI models Ollama keeps in memory / VRAM, and stops reloading
    them (memory search falls back to keyword search meanwhile)
  * drops the local Whisper model (speech recognition uses Groq anyway)
  * stops its background polling (system ticker, vitals warnings, nightly
    review) and stays silent unless you talk to it
  * lowers its own CPU priority and hands unused memory back to Windows
  * the orb already hides while a game is full-screen
Voice still works -- "Hey Jarvis" during a game is answered as usual.
When the game closes, everything returns to normal within about a minute.

GAME_MODE=auto (default) | off in .env. Voice: "game mode on/off".
"""
from __future__ import annotations

import ctypes
import gc
import json
import os
import threading
import time

GAMES = {
    "valorant-win64-shipping.exe", "valorant.exe", "cs2.exe", "csgo.exe", "fortniteclient-win64-shipping.exe",
    "gta5.exe", "gta5_enhanced.exe", "rocketleague.exe", "r5apex.exe", "r5apex_dx12.exe", "overwatch.exe",
    "leagueoflegends.exe", "league of legends.exe", "eldenring.exe", "cod.exe", "modernwarfare.exe",
    "rdr2.exe", "minecraft.windows.exe", "javaw.exe_minecraft", "robloxplayerbeta.exe", "dota2.exe",
    "destiny2.exe", "pubg.exe", "tslgame.exe", "rainbowsix.exe", "eafc25.exe", "eafc26.exe", "fifa23.exe",
    "cyberpunk2077.exe", "witcher3.exe", "marvel-win64-shipping.exe", "deadlock.exe", "helldivers2.exe",
    "palworld-win64-shipping.exe", "starrail.exe", "genshinimpact.exe", "zenlesszonezero.exe",
}
ENTER_AFTER = 15     # seconds a game must be running before game mode starts
EXIT_AFTER = 45      # seconds after the game closes before things resume
_active = False
_forced: bool | None = None   # None = automatic; True/False = owner's choice
_since: float = 0.0
_freed: dict = {}
_lock = threading.Lock()


def active() -> bool:
    return _active


def _setting() -> str:
    return os.getenv("GAME_MODE", "auto").strip().lower()


# ------------------------------------------------------------ detection

def running_games() -> list[str]:
    """Names of known game processes that are running (Windows only)."""
    if os.name != "nt":
        return []
    import ctypes.wintypes as wt

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ProcessID", wt.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                    ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wt.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]
    k = ctypes.windll.kernel32
    snap = k.CreateToolhelp32Snapshot(0x2, 0)
    found = []
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            name = entry.szExeFile.lower()
            if name in GAMES and name not in found:
                found.append(name)
            ok = k.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k.CloseHandle(snap)
    return found


def _fullscreen_app() -> bool:
    try:
        import ui_companion
        return ui_companion.foreground_is_fullscreen(0)
    except Exception:
        return False


def game_detected() -> bool:
    return bool(running_games()) or _fullscreen_app()


# ------------------------------------------------------------ actions

def _ollama_url() -> str:
    try:
        import config
        return getattr(config, "OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
    except Exception:
        return "http://127.0.0.1:11434"


def unload_ollama() -> list[str]:
    """Tell Ollama to drop every loaded model from RAM/VRAM right now."""
    import urllib.request
    base = _ollama_url()
    try:
        with urllib.request.urlopen(f"{base}/api/ps", timeout=2) as r:
            models = [m.get("name") for m in json.loads(r.read().decode()).get("models", []) if m.get("name")]
    except Exception:
        return []
    freed = []
    for name in models:
        for path, body in (("/api/generate", {"model": name, "keep_alive": 0}),
                           ("/api/embed", {"model": name, "input": "x", "keep_alive": 0})):
            try:
                req = urllib.request.Request(base + path, data=json.dumps(body).encode(),
                                             headers={"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=5).read()
                freed.append(name)
                break
            except Exception:
                continue
    return freed


def _kernel32():
    """kernel32 with 64-bit-safe signatures. 2026-11-14 (live log): every
    game-mode entry logged 'Jarvis 0 MB -> 0 MB' -- GetCurrentProcess's handle
    went through ctypes as a 32-bit int, so the memory calls got a bad handle."""
    import ctypes.wintypes as wt
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetCurrentProcess.restype = wt.HANDLE
    k.SetPriorityClass.argtypes = [wt.HANDLE, wt.DWORD]
    k.K32EmptyWorkingSet.argtypes = [wt.HANDLE]
    k.K32GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD]
    return k


def _set_priority(low: bool) -> None:
    if os.name != "nt":
        return
    try:
        k = _kernel32()
        k.SetPriorityClass(k.GetCurrentProcess(), 0x4000 if low else 0x20)  # BELOW_NORMAL / NORMAL
    except Exception:
        pass


def _trim_memory() -> None:
    gc.collect()
    if os.name != "nt":
        return
    try:
        k = _kernel32()
        k.K32EmptyWorkingSet(k.GetCurrentProcess())
    except Exception:
        pass


def jarvis_memory_mb() -> float:
    """Jarvis's own process memory (working set), MB."""
    if os.name != "nt":
        return 0.0
    try:
        import ctypes.wintypes as wt

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t), ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t), ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        k = _kernel32()
        if not k.K32GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return 0.0
        return round(pmc.WorkingSetSize / (1024 * 1024), 1)
    except Exception:
        return 0.0


def enter(reason: str = "") -> dict:
    global _active
    with _lock:
        if _active:
            return {"status": "ok", "message": "Game mode is already on."}
        before = jarvis_memory_mb()
        _active = True
        freed = unload_ollama()
        try:
            import stt_whisper
            stt_whisper._model = None
        except Exception:
            pass
        _set_priority(True)
        _trim_memory()
        after = jarvis_memory_mb()
        _freed.update(models=freed, before=before, after=after, since=time.time())
    print(f"[game] Game mode ON ({reason or 'manual'}): freed Ollama {freed or 'nothing'}, "
          f"Jarvis {before:.0f} MB -> {after:.0f} MB.")
    return {"status": "ok", "verified": True,
            "message": f"Game mode on. Freed {', '.join(freed) or 'no AI models'}; Jarvis went from about "
                       f"{before:.0f} MB to {after:.0f} MB and is running at low priority."}


def leave(reason: str = "") -> dict:
    global _active
    with _lock:
        if not _active:
            return {"status": "ok", "message": "Game mode is already off."}
        _active = False
        _set_priority(False)
    print(f"[game] Game mode OFF ({reason or 'manual'}).")
    return {"status": "ok", "verified": True, "message": "Game mode off -- back to normal."}


def set_game_mode(mode: str = "on") -> dict:
    """Turn game mode on or off, or back to automatic. Game mode frees
    Jarvis's memory and AI models and pauses background work so games run
    smoothly; voice still works.

    Args:
        mode: "on", "off" or "auto".
    """
    global _forced
    mode = (mode or "").strip().lower()
    if mode == "on":
        _forced = True
        return enter("owner asked")
    if mode == "off":
        _forced = False
        return leave("owner asked")
    _forced = None
    return {"status": "ok", "message": "Game mode is automatic again: it turns on when a game is running."}


def game_mode_status() -> dict:
    """Is game mode on, which games are running, and how much memory Jarvis uses."""
    games = running_games()
    return {"status": "ok", "active": _active, "games": games, "jarvis_mb": jarvis_memory_mb(),
            "message": (f"Game mode is {'on' if _active else 'off'}"
                        + (f" ({', '.join(games)} running)" if games else "")
                        + f". Jarvis is using about {jarvis_memory_mb():.0f} MB"
                        + (" (plus its dashboard window)." if os.name == "nt" else "."))}


def start_watcher(stop_event: threading.Event) -> None:
    """Every 5 s: turn game mode on after a game has run ENTER_AFTER seconds,
    off EXIT_AFTER seconds after it's gone. The owner's explicit on/off wins."""
    if _setting() == "off":
        return

    def loop():
        global _since
        seen_since, gone_since = None, None
        while not stop_event.wait(5):
            try:
                if _forced is not None:
                    continue
                playing = game_detected()
                now = time.time()
                if playing:
                    gone_since = None
                    seen_since = seen_since or now
                    if not _active and now - seen_since >= ENTER_AFTER:
                        enter(", ".join(running_games()) or "full-screen app")
                else:
                    seen_since = None
                    gone_since = gone_since or now
                    if _active and now - gone_since >= EXIT_AFTER:
                        leave("game closed")
            except Exception as exc:
                print(f"[game] watcher error: {exc}")
    threading.Thread(target=loop, name="game-mode", daemon=True).start()
