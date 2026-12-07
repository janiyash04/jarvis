"""Live check of the 2026-10-25 reliability fixes. Writes evals/results/reliability.md."""
import os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
from dotenv import load_dotenv; load_dotenv()
rows = []
def check(label, fn):
    t = time.time()
    try:
        out = fn()
    except Exception as e:
        out = f"ERROR {type(e).__name__}: {e}"
    rows.append(f"| {label} | {time.time()-t:.2f}s | {str(out)[:220].replace('|','/').replace(chr(10),' ')} |")
    print(rows[-1], flush=True)

import power_settings, stt_groq
check("power timeouts read", lambda: power_settings.get_power_timeouts()["summary"])
probe = os.path.join(ROOT, "evals", "results", "_stt_probe.wav")
if os.path.exists(probe):
    check("groq STT on probe", lambda: stt_groq.transcribe_wav_bytes(open(probe, "rb").read()))
import conversation_log
conversation_log.log_turn = lambda *a, **k: None
import gemini_client as gc
for p in ["What model are you running on and how many parameters does it have?",
          "What's my screen timeout set to right now?",
          "What's 17 times 23?",
          "Who are you?"]:
    check(f"ask: {p}", lambda p=p: gc.ask(p))
open(os.path.join(ROOT, "evals", "results", "reliability.md"), "w", encoding="utf-8").write(
    "| Check | Time | Result |\n|---|---|---|\n" + "\n".join(rows) + "\n")
