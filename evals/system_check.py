"""JARVIS full system check (2026-10-23). Read-only: sends no messages,
changes no settings, makes one tiny request per AI model. Writes
evals/results/system_check.md."""
import datetime, glob, importlib, json, os, py_compile, shutil, sqlite3, sys, time, traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
from dotenv import load_dotenv; load_dotenv()

rows = []
def rec(area, name, status, detail=""):
    rows.append((area, name, status, str(detail).replace("\n", " ")[:220]))

def check(area, name):
    def deco(fn):
        try:
            res = fn()
            if isinstance(res, tuple): rec(area, name, *res)
            else: rec(area, name, "PASS", res or "")
        except Exception as exc:
            rec(area, name, "FAIL", f"{type(exc).__name__}: {exc}")
        return fn
    return deco

# 1. Packages ---------------------------------------------------------------
for pkg in ["google.genai", "googleapiclient.discovery", "google.oauth2.credentials", "comtypes", "PIL",
            "pyautogui", "pyaudio", "speech_recognition", "openwakeword", "onnxruntime", "pygame",
            "requests", "edge_tts", "dotenv"]:
    @check("Packages", pkg)
    def _(pkg=pkg):
        importlib.import_module(pkg)

# 2. Jarvis modules ---------------------------------------------------------
for mod in ["config", "gemini_client", "computer_use", "ui_targets", "telegram_channel", "voice", "escalate",
            "fast_lane", "coding_handoff", "free_brain", "router", "metacog", "mind", "memory", "reminders",
            "google_services", "desktop.runtime", "agent.catalog", "agent.gateway", "prompts.loader", "watch_mode"]:
    @check("Modules", mod)
    def _(mod=mod):
        importlib.import_module(mod)

# 3. Code compiles --------------------------------------------------------------
@check("Code", "all files compile")
def _():
    bad = []
    files = glob.glob("*.py") + [f for f in glob.glob("*/*.py") if not f.startswith(("venv", "_to_delete"))]
    for f in files:
        try: py_compile.compile(f, doraise=True)
        except Exception as e: bad.append(f)
    return ("PASS", f"{len(files)} files") if not bad else ("FAIL", f"broken: {bad}")

# 4. Every tool wired to real code --------------------------------------------
@check("Tools", "every catalog tool resolves")
def _():
    from agent import catalog
    missing = []
    specs = catalog.all_specs()
    for s in specs:
        try:
            if not hasattr(importlib.import_module(s.module), s.attribute): missing.append(s.name)
        except Exception as e:
            missing.append(f"{s.name} ({type(e).__name__})")
    return ("PASS", f"{len(specs)} tools") if not missing else ("FAIL", f"{len(missing)} broken: {missing[:12]}")

@check("Tools", "prompt composes")
def _():
    import gemini_client
    text = gemini_client._prompt_composer.compose("what's on my calendar")
    return f"{len(text)} chars (~{len(text)//4} tokens)"

# 5. Keys present (names only) -----------------------------------------------
for key in ["GEMINI_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_OWNER_ID", "TELEGRAM_RELAY_URL", "TELEGRAM_RELAY_KEY",
            "OPENROUTER_API_KEY", "NVIDIA_API_KEY", "GROQ_API_KEY"]:
    rec("Config", key, "PASS" if os.getenv(key, "").strip() else "FAIL", "set" if os.getenv(key, "").strip() else "missing")
rec("Config", "LOCAL_FIRST", "INFO", os.getenv("LOCAL_FIRST", "auto"))

# 6. AI models ------------------------------------------------------------------
def classify(text):
    t = text.lower()
    if "429" in t or "quota" in t or "resource_exhausted" in t: return "WARN", "out of free quota right now"
    if any(c in t for c in ("503", "unavailable", "overloaded", "504", "deadline")): return "WARN", "busy (503/504)"
    if "401" in t or "invalid api key" in t or "403" in t: return "FAIL", "key rejected"
    if "404" in t or "not found" in t: return "FAIL", "model not found"
    return "FAIL", text[:150]

import config
gem_models = list(dict.fromkeys([config.GEMINI_FAST_MODEL, *config.GEMINI_FAST_FALLBACKS, *config.GEMINI_STRONG_MODELS]))
for model in gem_models:
    @check("Models", f"gemini {model}")
    def _(model=model):
        import genai_factory
        client = genai_factory.make_client(30.0)
        t = time.time()
        try:
            r = client.models.generate_content(model=model, contents="Reply with just OK")
        except Exception as e:
            return classify(str(e))
        return "PASS", f"{time.time()-t:.1f}s"

import requests
def oa_call(url, key, model):
    t = time.time()
    r = requests.post(url, headers={"Authorization": f"Bearer {key}", "User-Agent": "jarvis/1.0"},
                      json={"model": model, "messages": [{"role": "user", "content": "Reply with just OK"}], "max_tokens": 200},
                      timeout=60)
    if r.status_code >= 400:
        return classify(f"{r.status_code} {r.text[:200]}")
    return "PASS", f"{time.time()-t:.1f}s"

providers = [
    ("groq " + (os.getenv("GROQ_FAST_MODEL") or "openai/gpt-oss-120b"), "https://api.groq.com/openai/v1/chat/completions", "GROQ_API_KEY", os.getenv("GROQ_FAST_MODEL") or "openai/gpt-oss-120b"),
    ("nvidia " + os.getenv("NVIDIA_MODEL", "moonshotai/kimi-k3"), "https://integrate.api.nvidia.com/v1/chat/completions", "NVIDIA_API_KEY", os.getenv("NVIDIA_MODEL", "moonshotai/kimi-k3")),
    ("openrouter nemotron", "https://openrouter.ai/api/v1/chat/completions", "OPENROUTER_API_KEY", "nvidia/nemotron-3-ultra-550b-a55b:free"),
]
for name, url, keyenv, model in providers:
    @check("Models", name)
    def _(url=url, keyenv=keyenv, model=model):
        return oa_call(url, os.getenv(keyenv, ""), model)

@check("Models", "nvidia vision backup model")
def _():
    import computer_use
    model = os.getenv("NVIDIA_VISION_MODEL") or computer_use._VISION_BACKUPS["nvidia"][2]
    return oa_call("https://integrate.api.nvidia.com/v1/chat/completions", os.getenv("NVIDIA_API_KEY", ""), model)

@check("Models", "computer-use vision backups")
def _():
    import computer_use
    return "INFO", ", ".join(computer_use._backup_models())

@check("Models", "ollama (local)")
def _():
    try:
        r = requests.get(getattr(config, "OLLAMA_URL", "http://localhost:11434") + "/api/tags", timeout=3)
        names = [m["name"] for m in r.json().get("models", [])]
        return "INFO", f"running; models {names} (local tier is {os.getenv('LOCAL_FIRST','auto')})"
    except Exception:
        return "INFO", "not running (fine: LOCAL_FIRST=off)"

@check("Models", "nvidia catalog (for replacing retired models)")
def _():
    r = requests.get("https://integrate.api.nvidia.com/v1/models",
                     headers={"Authorization": f"Bearer {os.getenv('NVIDIA_API_KEY','')}", "User-Agent": "jarvis/1.0"}, timeout=30)
    ids = sorted(m["id"] for m in r.json().get("data", []))
    open(os.path.join(ROOT, "evals", "results", "nvidia_models.txt"), "w").write("\n".join(ids))
    return "INFO", f"{len(ids)} models listed"

@check("Models", "ollama loaded models")
def _():
    try:
        r = requests.get(getattr(config, "OLLAMA_URL", "http://localhost:11434") + "/api/ps", timeout=3).json()
        return "INFO", [(m["name"], f"{m.get('size',0)//1_000_000} MB") for m in r.get("models", [])]
    except Exception:
        return "INFO", "ollama not running"

# 7. Google ---------------------------------------------------------------------
GOOGLE_INTERACTIVE = "--google-signin" in sys.argv
if not GOOGLE_INTERACTIVE:
    # Don't pop a browser sign-in during a check: test the saved sign-in only.
    import google_services
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    def _saved_creds():
        c = Credentials.from_authorized_user_file(google_services.TOKEN_FILE, google_services.SCOPES)
        if not c.valid:
            c.refresh(Request())
        return c
    google_services._get_credentials = _saved_creds

@check("Google", "calendar read")
def _():
    from googleapiclient.discovery import build
    import google_services
    svc = build("calendar", "v3", credentials=google_services._get_credentials(), cache_discovery=False)
    now = datetime.datetime.utcnow().isoformat() + "Z"
    items = svc.events().list(calendarId="primary", timeMin=now, maxResults=3, singleEvents=True, orderBy="startTime").execute().get("items", [])
    return f"{len(items)} upcoming events readable"

@check("Google", "gmail read")
def _():
    from googleapiclient.discovery import build
    import google_services
    svc = build("gmail", "v1", credentials=google_services._get_credentials(), cache_discovery=False)
    prof = svc.users().getProfile(userId="me").execute()
    return f"mailbox reachable ({prof.get('messagesTotal', '?')} messages)"

# 8. Telegram + relay ------------------------------------------------------------
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
RELAY = os.getenv("TELEGRAM_RELAY_URL", "").strip().rstrip("/")

@check("Telegram", "bot token valid")
def _():
    r = requests.get(f"https://api.telegram.org/bot{TOKEN}/getMe", timeout=15).json()
    return ("PASS", "@" + r["result"]["username"]) if r.get("ok") else ("FAIL", r)

@check("Telegram", "webhook points at relay")
def _():
    info = requests.get(f"https://api.telegram.org/bot{TOKEN}/getWebhookInfo", timeout=15).json().get("result", {})
    url = info.get("url", "")
    pending = info.get("pending_update_count", 0)
    err = info.get("last_error_message", "")
    ok = RELAY and url.startswith(RELAY)
    detail = f"pending={pending}" + (f", last error: {err}" if err else "")
    return ("PASS" if ok and not err else "WARN" if ok else "FAIL", detail if ok else f"webhook is '{url}' -- {detail}")

@check("Telegram", "relay online")
def _():
    r = requests.get(RELAY + "/", timeout=15)
    return ("PASS", r.text.strip()[:60]) if r.ok else ("FAIL", r.status_code)

@check("Telegram", "relay has /wake support (new worker deployed)")
def _():
    r = requests.get(RELAY + "/helper/poll", timeout=15)
    if r.status_code == 401: return "PASS", "new worker is live"
    if r.status_code == 404: return "WARN", "old worker still deployed -- /wake won't work until worker.js is re-deployed"
    return "WARN", f"unexpected {r.status_code}"

# 9. Screen, input, UI automation ----------------------------------------------
@check("Screen", "capture + input size")
def _():
    from PIL import ImageGrab
    import pyautogui
    img = ImageGrab.grab()
    return f"screenshot {img.size}, input {tuple(pyautogui.size())}"

@check("Screen", "numbered targets (UI Automation)")
def _():
    import ui_targets
    t = time.time()
    targets, space = ui_targets.collect()
    return ("PASS" if targets else "WARN", f"{len(targets)} targets in {time.time()-t:.2f}s, space {space}")

# 10. Voice ---------------------------------------------------------------------
@check("Voice", "microphones")
def _():
    import pyaudio
    pa = pyaudio.PyAudio()
    mics = [pa.get_device_info_by_index(i)["name"] for i in range(pa.get_device_count())
            if pa.get_device_info_by_index(i).get("maxInputChannels", 0) > 0]
    pa.terminate()
    return ("PASS" if mics else "FAIL", f"{len(mics)} input devices, e.g. {mics[:2]}")

@check("Voice", "local JARVIS voice model")
def _():
    path = os.path.join(ROOT, "voices", "jarvis-high.onnx")
    return ("PASS", f"{os.path.getsize(path)//1_000_000} MB") if os.path.exists(path) else ("FAIL", "missing")

@check("Voice", "wake word model")
def _():
    import openwakeword
    from openwakeword.model import Model
    Model(wakeword_models=["hey_jarvis"])
    return "hey_jarvis loads"

# 11. Data ------------------------------------------------------------------------
for db in sorted(glob.glob("*.db")):
    @check("Data", db)
    def _(db=db):
        con = sqlite3.connect(db)
        ok = con.execute("PRAGMA integrity_check").fetchone()[0]
        tables = con.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
        con.close()
        return ("PASS" if ok == "ok" else "FAIL", f"integrity {ok}, {tables} tables, {os.path.getsize(db)//1024} KB")

@check("Data", "reminders")
def _():
    import reminders
    return "INFO", reminders.list_reminders()[:150]

# 12. Machine -------------------------------------------------------------------
@check("Machine", "disk free")
def _():
    free = shutil.disk_usage(ROOT).free / 1e9
    return ("PASS" if free > 10 else "WARN", f"{free:.0f} GB free on C:")

@check("Machine", "memory use")
def _():
    import escalate
    p = escalate.memory_pressure()
    return ("PASS" if p < 0.85 else "WARN", f"{p*100:.0f}% RAM in use")

@check("Machine", "crash state")
def _():
    s = json.load(open(os.path.join(ROOT, ".release", "crash-state.json")))
    return ("PASS" if not s.get("safe_mode") else "FAIL", f"safe_mode={s.get('safe_mode')}, crashes={s.get('consecutive_crashes')}, last run ended cleanly={not s.get('active')}")

@check("Machine", "Claude Code for coding handoff")
def _():
    import coding_handoff
    p = coding_handoff.claude_code_path()
    return ("PASS", p) if p else ("INFO", "not installed -- handoff uses Claude in the browser instead")

# 13. Log health ------------------------------------------------------------------
@check("Logs", "errors in last 3000 log lines")
def _():
    lines = open("jarvis.log", encoding="utf-8", errors="ignore").read().splitlines()[-3000:]
    bad = [l for l in lines if "Traceback" in l or " ERROR " in l or "[error]" in l.lower()]
    return ("PASS" if len(bad) < 5 else "WARN", f"{len(bad)} error lines; last: {bad[-1][:120] if bad else '-'}")

# Report ---------------------------------------------------------------------------
counts = {s: sum(1 for r in rows if r[2] == s) for s in ("PASS", "WARN", "FAIL", "INFO")}
out = [f"# JARVIS system check -- {datetime.datetime.now():%Y-%m-%d %H:%M}", "",
       f"**{counts['PASS']} pass, {counts['WARN']} warn, {counts['FAIL']} fail** ({counts['INFO']} info)", "",
       "| Area | Check | Result | Detail |", "|---|---|---|---|"]
out += [f"| {a} | {n} | {s} | {d.replace('|', '/')} |" for a, n, s, d in rows]
os.makedirs(os.path.join(ROOT, "evals", "results"), exist_ok=True)
open(os.path.join(ROOT, "evals", "results", "system_check.md"), "w", encoding="utf-8").write("\n".join(out) + "\n")
print("\n".join(out))
