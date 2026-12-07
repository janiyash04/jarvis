"""2026-11-07 build check: Claude Code present? text-first planner, specialists,
browser shortcut URL, sleep review dry run. Writes evals/results/new_features.md."""
import os, subprocess, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
from dotenv import load_dotenv; load_dotenv()
lines = []
def row(name, fn):
    t = time.time()
    try:
        out = fn()
    except Exception as e:
        out = f"ERROR {type(e).__name__}: {e}"
    lines.append(f"| {name} | {time.time()-t:.1f}s | {str(out)[:300].replace('|','/').replace(chr(10),' ')} |")
    print(lines[-1], flush=True)

import claude_worker
def cc():
    exe = claude_worker.executable()
    if not exe:
        return "NOT INSTALLED"
    v = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30, shell=exe.endswith(".cmd"))
    return f"{exe} {v.stdout.strip() or v.stderr.strip()[:100]}"
row("Claude Code", cc)

import computer_use as cu
row("text planner models", lambda: cu._text_models())
def planner():
    prompt = (cu._SYSTEM % {"actions": "|".join(cu.ACTIONS)} + "\nOWNER'S GOAL: play music in Spotify\nSTEP 1 of at most 10.\n"
              "ON-SCREEN TARGETS:\n[1] button \"Search\"\n[2] button \"Play\"\n[3] button \"Next\"\n[4] listitem \"Liked Songs\"\n"
              "ACTIVE WINDOW: Spotify Premium\n" + cu._TEXT_SYSTEM_ADDENDUM)
    m = cu._text_models()[0]
    return cu._parse_action(cu._text_call(m, prompt))
row("text planner step", planner)

import specialists
row("specialist (review)", lambda: specialists.ask("review", "In one sentence: why is the sky blue?", max_tokens=200))
row("research brief", lambda: (lambda r: (r.get("by"), r.get("cited"), r.get("brief", r.get("message", ""))[:150]))(
    specialists.research_brief("what is the Gemini Live API")))
import browser_shortcuts
row("browser shortcut url", lambda: browser_shortcuts.build_url("youtube", "lofi beats"))
import sleep_mode
row("sleep: mistakes found (24h)", lambda: len(sleep_mode.mistakes(sleep_mode._since(24))))
row("sleep: verified runs (7d)", lambda: [r["goal"] for r in sleep_mode.successful_runs(sleep_mode._since(24*7))][:3])
row("sleep: apps worth a skill (7d)", lambda: sleep_mode.slow_apps(sleep_mode._since(24*7)))
os.makedirs("evals/results", exist_ok=True)
open("evals/results/new_features.md", "w", encoding="utf-8").write("| Check | Time | Result |\n|---|---|---|\n" + "\n".join(lines) + "\n")
