"""JARVIS environment doctor -- 2026-07-15 (COMPARISON.md Phase A).

Run this BEFORE launching JARVIS, with the same interpreter that will run it:

    venv\\Scripts\\python doctor.py      (the venv -- what start_jarvis.vbs uses)
    python doctor.py                     (or system Python, if that's your setup)

WHY THIS EXISTS: the live log shows repeated launch failures from the
environment, not the code -- `ModuleNotFoundError: numpy` (07-13),
`ModuleNotFoundError: webview` (07-14) -- because start_jarvis.vbs runs the
venv while the dependencies were installed into system Python. This script
answers, in ten seconds, "will THIS interpreter actually run JARVIS?" and
prints the exact fix command for anything that won't.

Scope: environment, dependencies, config, and assets only. Subsystem health
(voice manager, camera, plugins, databases in depth) is the existing
read-only self-check: `python scripts/health_check.py` or saying
"run a self check" to JARVIS.

Pure stdlib; safe to run any time; changes nothing.
"""

import importlib.util
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# requirement -> importable module name (they often differ)
REQUIRED = [
    ("google-genai", "google.genai"),
    ("SpeechRecognition", "speech_recognition"),
    ("pyttsx3", "pyttsx3"),
    ("pyaudio", "pyaudio"),
    ("python-dotenv", "dotenv"),
    ("pystray", "pystray"),
    ("Pillow", "PIL"),
    ("google-auth-oauthlib", "google_auth_oauthlib"),
    ("google-api-python-client", "googleapiclient"),
    ("edge-tts", "edge_tts"),
    ("pygame", "pygame"),
    ("numpy", "numpy"),
    ("piper-tts", "piper"),
    ("pywin32", "win32clipboard"),
    ("requests", "requests"),
    ("pywebview", "webview"),
]
OPTIONAL = [
    ("mediapipe (gesture/hand-cursor)", "mediapipe"),
    ("opencv-python (camera)", "cv2"),
    ("pyautogui (input control)", "pyautogui"),
    ("staticmap (map fallback)", "staticmap"),
    ("pythonnet (embedding)", "clr"),
]
ASSETS = [
    ("shell.html (the dashboard UI)", ROOT / "shell.html"),
    ("voices/jarvis-high.onnx (JARVIS voice; falls back to edge-tts)", ROOT / "voices" / "jarvis-high.onnx"),
    ("prompts/identity.md (prompt layers)", ROOT / "prompts" / "identity.md"),
]

_passed = 0
_failed = 0
_warned = 0


def _ok(label: str) -> None:
    global _passed
    _passed += 1
    print(f"  [ OK ] {label}")


def _fail(label: str, fix: str) -> None:
    global _failed
    _failed += 1
    print(f"  [FAIL] {label}\n         fix: {fix}")


def _warn(label: str, note: str) -> None:
    global _warned
    _warned += 1
    print(f"  [warn] {label} -- {note}")


def _importable(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except Exception:
        return False


def main() -> int:
    print(f"JARVIS doctor -- interpreter: {sys.executable}")
    print(f"                 python {sys.version.split()[0]}, project: {ROOT}\n")

    print("Interpreter")
    if sys.version_info >= (3, 11):
        _ok(f"Python {sys.version.split()[0]}")
    else:
        _fail(
            f"Python {sys.version.split()[0]} is too old",
            "install Python 3.12 and recreate the venv: py -3.12 -m venv venv",
        )
    venv_python = ROOT / "venv" / "Scripts" / "python.exe"
    running_in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    if venv_python.exists() and not running_in_venv:
        _warn(
            "a venv exists but this is NOT it",
            "start_jarvis.vbs launches the venv -- run this doctor with "
            "venv\\Scripts\\python doctor.py to test what will actually run",
        )

    print("\nRequired packages (this interpreter)")
    missing = []
    for req, module in REQUIRED:
        if _importable(module):
            _ok(req)
        else:
            missing.append(req)
            _fail(f"{req} (module '{module}')", f"pip install {req}")
    if missing:
        print(f"\n         one-shot fix: pip install {' '.join(missing)}")

    print("\nOptional packages")
    for label, module in OPTIONAL:
        if _importable(module):
            _ok(label)
        else:
            _warn(label, "not installed; that feature degrades gracefully")

    print("\nConfiguration")
    env_path = ROOT / ".env"
    if not env_path.exists():
        _fail(".env is missing", "copy .env.example to .env and add your GEMINI_API_KEY")
    else:
        content = env_path.read_text(encoding="utf-8", errors="ignore")
        has_key = any(
            line.split("=", 1)[1].strip()
            for line in content.splitlines()
            if line.strip().startswith("GEMINI_API_KEY=") and "=" in line
        )
        if has_key:
            _ok(".env with GEMINI_API_KEY")
        else:
            _fail("GEMINI_API_KEY is empty", "paste your key from https://aistudio.google.com/apikey into .env")

    print("\nAssets")
    for label, path in ASSETS:
        if path.exists():
            _ok(label)
        elif "voice" in label:
            _warn(label, "missing; edge-tts fallback voice will be used")
        else:
            _fail(label, f"restore {path.name} -- JARVIS can't start without it")

    print("\nDatabases (read-only quick check)")
    for db in ("jarvis_memory.db", "jarvis_tasks.db", "jarvis_automation.db"):
        path = ROOT / db
        if not path.exists():
            _warn(db, "not created yet; it will be on first use")
            continue
        try:
            uri = f"file:{path.as_posix()}?mode=ro"
            with sqlite3.connect(uri, uri=True, timeout=3) as conn:
                result = conn.execute("PRAGMA quick_check").fetchone()
            if result and result[0] == "ok":
                _ok(db)
            else:
                _fail(db, "integrity check failed -- restore from a backup (scripts/backup_data.py)")
        except Exception as exc:
            _warn(db, f"couldn't check ({exc})")

    print("\nLocal model tier (optional)")
    try:
        sys.path.insert(0, str(ROOT))
        from providers.ollama import ollama_available

        available, reason = ollama_available()
        if available:
            _ok("Ollama is running -- local fallback and privacy-safe requests enabled")
        else:
            _warn("Ollama not reachable", f"({reason}) install from https://ollama.com and `ollama pull llama3.2` for quota-proof local answers")
    except Exception as exc:
        _warn("Ollama probe skipped", str(exc))

    print(f"\nResult: {_passed} ok, {_warned} warnings, {_failed} failures.")
    if _failed:
        print("Fix the failures above, re-run doctor.py, then launch JARVIS.")
    else:
        print("This interpreter can run JARVIS. Deeper subsystem checks: python scripts/health_check.py")
    return 1 if _failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
