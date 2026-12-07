"""2026-10-30: can Jarvis open installed apps (ChatGPT etc.)? Is auto-start on?
Writes evals/results/open_apps.md. Opens ChatGPT once, end to end."""
import os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
from dotenv import load_dotenv; load_dotenv()
lines = []
def log(x):
    lines.append(x); print(x, flush=True)

from release.startup import StartupManager
sm = StartupManager()
st = sm.status()
log(f"auto-start before: {st.enabled}")
if not st.enabled:
    sm.enable(ROOT)
    log(f"auto-start now: {sm.status().enabled} ({sm.launcher})")

from desktop import installed_apps
t = time.time(); apps = installed_apps.catalog(refresh=True)
log(f"installed apps found: {len(apps)} in {time.time()-t:.1f}s")
from desktop.applications import ApplicationResolver
r = ApplicationResolver()
for name in ["chatgpt", "spotify", "discord", "valorant", "whatsapp", "steam", "notepad", "youtube", "claude", "riot client"]:
    rec = r.resolve(name)
    log(f"resolve {name!r}: " + (f"{rec.display_name} -> {rec.launch_command[0][:90]} ({rec.metadata.get('source','builtin')})" if rec else "NOT FOUND"))

import conversation_log
conversation_log.log_turn = lambda *a, **k: None
import gemini_client as gc
t = time.time(); reply = gc.ask("open chatgpt")
log(f"ask('open chatgpt') {time.time()-t:.1f}s -> {reply}")
os.makedirs("evals/results", exist_ok=True)
open("evals/results/open_apps.md", "w", encoding="utf-8").write("\n".join(lines) + "\n")
