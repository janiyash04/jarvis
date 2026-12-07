"""Jarvis's nightly sleep (2026-11-07).

Inspired by Google's "sleep" research (Oct 2026): learning splits into an
awake phase (take in new things) and a sleep phase (consolidate them).
Jarvis can't retrain Gemini, so it consolidates its own MEMORY instead.
Between 1 and 6 am, once a day, while nobody is talking to it, it:

  1. tidies memory (merge duplicates, keep durable facts from the day's chats)
  2. learns from the day's MISTAKES -- the honesty guard's corrections, failed
     tools, "I struggled" moments -- and stores them as lessons it recalls
     on similar tasks
  3. remembers HOW it succeeded: verified screen-control runs are saved as
     procedures (the steps that worked)
  4. spots apps it keeps driving slowly by screen control and suggests
     learning a proper skill for them (Claude Code does the learning)
  5. writes logs/sleep-<date>.md and sends a short summary on Telegram

The thinking is done by free specialist AIs (specialists.py), not Gemini.
Nothing is deleted: lessons and procedures are added; facts are only merged
by the existing duplicate check.
"""
from __future__ import annotations

import datetime
import json
import re
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG = ROOT / "jarvis.log"
REPORT_DIR = ROOT / "logs"
WINDOW = (1, 6)            # local hours when sleep may run
IDLE_MINUTES = 20
_last_activity = time.time()
_running = threading.Lock()

_MISTAKE_RE = re.compile(
    r"guard: Replaced|\[metacog\] struggled|state=(failed|denied|timed_out)|"
    r"I stopped after checking|ran out of steps|repeating the same action|didn't confirm it", re.I)
_TS = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")


def touch() -> None:
    """Call on every user turn so sleep never runs mid-conversation."""
    global _last_activity
    _last_activity = time.time()


def _since(hours: float = 24) -> list[str]:
    cutoff = datetime.datetime.now() - datetime.timedelta(hours=hours)
    try:
        lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-20000:]
    except OSError:
        return []
    out = []
    for line in lines:
        m = _TS.match(line)
        if m:
            try:
                if datetime.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S") < cutoff:
                    continue
            except ValueError:
                continue
        out.append(line)
    return out


def mistakes(lines: list[str]) -> list[str]:
    """Each mistake with the user request that led to it."""
    found, last_request = [], ""
    for line in lines:
        req = re.search(r"\] You: (.*)$|^\S+ \S+ You: (.*)$", line)
        if req:
            last_request = (req.group(1) or req.group(2) or "").strip()
        if _MISTAKE_RE.search(line):
            item = f"request: {last_request[:120]!r} -> {line[24:].strip()[:220]}"
            if item not in found:
                found.append(item)
    return found[-40:]


def successful_runs(lines: list[str]) -> list[dict]:
    """Screen-control runs that the final check VERIFIED, with their steps."""
    runs, current = [], None
    for line in lines:
        start = re.search(r"\[computer_use\] starting: (.*?) \(max \d+ steps\)", line)
        if start:
            current = {"goal": start.group(1), "steps": []}
            continue
        if current is None:
            continue
        step = re.search(r"\[computer_use\] \d+\. (.+?)(?: \(confidence| --|$)", line)
        if step and "reflect" not in line:
            current["steps"].append(step.group(1).strip())
        if "tool=computer.operate state=verified" in line:
            if current["steps"]:
                runs.append(current)
            current = None
        elif "tool=computer.operate state=" in line:
            current = None
    return runs


def slow_apps(lines: list[str], minimum: int = 2) -> list[str]:
    """Apps Jarvis drove by screen control at least `minimum` times."""
    counts: dict[str, int] = {}
    try:
        from desktop import installed_apps
        names = [display for display, _target in installed_apps.catalog().values()]
    except Exception:
        names = []
    for line in lines:
        start = re.search(r"\[computer_use\] starting: (.*?) \(max", line)
        if not start:
            continue
        goal = start.group(1).lower()
        for name in names:
            if len(name) >= 4 and re.search(rf"\b{re.escape(name.lower())}\b", goal):
                counts[name] = counts.get(name, 0) + 1
    try:
        import app_skills
        learned = {e.get("app", "").lower() for e in app_skills._load().values()}
    except Exception:
        learned = set()
    return [n for n, c in sorted(counts.items(), key=lambda kv: -kv[1]) if c >= minimum and n.lower() not in learned]


def _lessons_from(mistake_list: list[str]) -> list[dict]:
    if not mistake_list:
        return []
    import specialists
    prompt = (
        "You are reviewing a personal assistant's mistakes from today. For each distinct problem, write a "
        "lesson the assistant should apply next time. Be concrete (which app/task, what to do differently). "
        "Skip noise such as one-off network blips or the free AI quota running out. "
        'Reply ONLY with JSON: {"lessons": [{"goal": "<kind of task>", "lesson": "<what to do next time>"}]} '
        "(at most 6).\n\nTODAY'S MISTAKES:\n" + "\n".join(mistake_list)
    )
    text, _who = specialists.ask("review", prompt, max_tokens=900)
    match = re.search(r"\{.*\}", text, re.S)
    data = json.loads(match.group(0)) if match else {}
    out = []
    for item in (data.get("lessons") or [])[:6]:
        goal, lesson = str(item.get("goal", "")).strip(), str(item.get("lesson", "")).strip()
        if goal and lesson:
            out.append({"goal": goal[:120], "lesson": lesson[:300]})
    return out


def run_sleep(force: bool = False) -> dict:
    """Run the nightly review now. Returns what was learned."""
    if not _running.acquire(blocking=False):
        return {"status": "failed", "message": "I'm already reviewing."}
    report = {"date": datetime.date.today().isoformat(), "lessons": [], "procedures": [],
              "suggest_learning": [], "memory": "", "errors": []}
    try:
        import mind
        try:
            report["memory"] = mind.consolidate()
        except Exception as exc:
            report["errors"].append(f"consolidate: {exc}")
        lines = _since(24)
        try:
            for item in _lessons_from(mistakes(lines)):
                mind.remember_lesson(item["goal"], item["lesson"])
                report["lessons"].append(item)
        except Exception as exc:
            report["errors"].append(f"lessons: {exc}")
        try:
            import memory
            for run in successful_runs(lines)[:5]:
                steps = " -> ".join(run["steps"][:12])
                memory.remember_procedure(run["goal"][:80], steps)
                report["procedures"].append(run["goal"][:80])
        except Exception as exc:
            report["errors"].append(f"procedures: {exc}")
        try:
            report["suggest_learning"] = slow_apps(_since(24 * 7))[:3]
        except Exception as exc:
            report["errors"].append(f"apps: {exc}")
        try:
            mind._set_meta("last_sleep", report["date"])
        except Exception:
            pass
        _write_report(report)
        summary = _summary(report)
        try:
            import telegram_channel
            telegram_channel.notify(summary)
        except Exception:
            pass
        return {"status": "ok", "message": summary, "report": report}
    finally:
        _running.release()


def _summary(r: dict) -> str:
    bits = [f"Overnight review ({r['date']}):"]
    bits.append(f"{len(r['lessons'])} lesson(s) learned from mistakes" if r["lessons"] else "no new mistakes to learn from")
    if r["procedures"]:
        bits.append(f"saved how I did: {', '.join(r['procedures'][:3])}")
    if r["suggest_learning"]:
        bits.append("I keep clicking around in " + ", ".join(r["suggest_learning"])
                    + " -- want me to learn proper skills for them?")
    return " ".join([bits[0]] + ["- " + b for b in bits[1:]])


def _write_report(r: dict) -> None:
    try:
        REPORT_DIR.mkdir(exist_ok=True)
        lines = [f"# Sleep report {r['date']}", "", f"Memory: {r['memory']}", "", "## Lessons"]
        lines += [f"- **{l['goal']}**: {l['lesson']}" for l in r["lessons"]] or ["- none"]
        lines += ["", "## Procedures saved"] + ([f"- {p}" for p in r["procedures"]] or ["- none"])
        lines += ["", "## Apps worth a skill"] + ([f"- {a}" for a in r["suggest_learning"]] or ["- none"])
        if r["errors"]:
            lines += ["", "## Problems during the review"] + [f"- {e}" for e in r["errors"]]
        (REPORT_DIR / f"sleep-{r['date']}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception as exc:
        print(f"[sleep] couldn't write the report: {exc}")


def due(now: datetime.datetime | None = None, last: str = "", idle_seconds: float | None = None) -> bool:
    try:
        import game_mode
        if game_mode.active():
            return False
    except Exception:
        pass
    now = now or datetime.datetime.now()
    idle = (time.time() - _last_activity) if idle_seconds is None else idle_seconds
    return WINDOW[0] <= now.hour < WINDOW[1] and last != now.date().isoformat() and idle >= IDLE_MINUTES * 60


def start_scheduler(stop_event: threading.Event) -> None:
    """Background thread: checks every 10 minutes whether it's time to sleep."""
    def loop():
        while not stop_event.wait(600):
            try:
                import mind
                last = mind._get_meta("last_sleep") or ""
                if due(last=last):
                    print("[sleep] Starting the nightly review.")
                    result = run_sleep()
                    print(f"[sleep] {result.get('message', '')[:300]}")
            except Exception as exc:
                print(f"[sleep] nightly review failed: {exc}")
    threading.Thread(target=loop, name="sleep-scheduler", daemon=True).start()


def review_day_now() -> dict:
    """Do the overnight review right now (learn from today's mistakes, save
    what worked, tidy memory). Use when the owner asks Jarvis to reflect on
    or review its day."""
    return run_sleep(force=True)
