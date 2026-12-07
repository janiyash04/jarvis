"""
Long-running background research -- 2026-07-10 "combined Jarvis" pass
(directly inspired by maninalabs' "researched a topic for 12 straight hours
and came back with useful information").

start_background_research(topic, hours) spawns a daemon thread that keeps
an agenda of open questions about the topic and works through it in rounds:
search the web -> read a couple of sources -> extract findings + new
follow-up questions with Gemini -> repeat. When the time budget is spent
(or on request), it synthesizes everything into a final report that is
spoken, shown on the dashboard, saved as a markdown file next to this
script, and distilled into a handful of remembered facts so Jarvis KEEPS
what it learned across restarts.

Pacing is deliberate, not just latency tolerance: the free Gemini tier has
a shared daily request budget (config.GEMINI_RPD_LIMIT, default 1000) that
this must not eat out from under the interactive assistant. Rounds are
spread evenly across the requested duration, capped at 60 rounds total
(~2 API calls per round + 1 final synthesis), so even a 12-hour run costs
roughly 120 requests.

One research job at a time -- a second start request while one is running
is refused with the current status instead of silently queuing.
"""

import datetime
import re
import threading
import time
from pathlib import Path

import config
import dashboard_bridge
import memory
from webtools import _search_urls, _strip_html, _UA

_REPORTS_DIR = Path(__file__).parent / "research_reports"

_lock = threading.Lock()
_state = {
    "running": False, "topic": None, "started": None, "ends": None,
    "rounds_done": 0, "rounds_total": 0, "findings": [], "questions": [],
    "sources": [], "report_path": None, "stop_requested": False,
}


def _ai(prompt: str, strong: bool = False) -> str:
    # 2026-11-07: specialists first (free, non-Gemini); Gemini below is the fallback.
    try:
        import specialists
        return specialists.ask("research" if strong else "review", prompt, allow_gemini=False)[0]
    except Exception:
        pass
    from google import genai
    import genai_factory
    client = genai_factory.make_client(120.0)
    model = config.GEMINI_STRONG_MODEL if strong else "gemini-3.1-flash-lite"
    try:
        resp = client.models.generate_content(model=model, contents=prompt)
    except Exception:
        resp = client.models.generate_content(model="gemini-3.1-flash-lite", contents=prompt)
    return (resp.text or "").strip()


def _fetch(url: str, cap: int = 2500) -> str:
    import requests
    resp = requests.get(url, headers=_UA, timeout=12)
    resp.raise_for_status()
    return _strip_html(resp.text)[:cap]


def _research_round(topic: str) -> None:
    with _lock:
        question = _state["questions"].pop(0) if _state["questions"] else topic
    try:
        sources = _search_urls(question, limit=3)
    except Exception:
        return
    excerpts = []
    for title, url in sources:
        if len(excerpts) >= 2:
            break
        try:
            text = _fetch(url)
            if len(text) > 300:
                excerpts.append((title, url, text))
                with _lock:
                    if url not in [u for _, u in _state["sources"]]:
                        _state["sources"].append((title, url))
        except Exception:
            continue
    if not excerpts:
        return
    joined = "\n\n".join(f"SOURCE: {t} ({u})\n{x}" for t, u, x in excerpts)
    answer = _ai(
        f"Research topic: {topic}\nCurrent question: {question}\n\n"
        "From the source excerpts below, write 2-4 concrete factual findings "
        "(one line each, prefixed 'FINDING:'), then 1-2 sharp follow-up "
        "questions that would deepen the research (one line each, prefixed "
        f"'NEXT:').\n\n{joined}"
    )
    with _lock:
        for line in answer.splitlines():
            line = line.strip()
            if line.upper().startswith("FINDING:"):
                _state["findings"].append(line[8:].strip())
            elif line.upper().startswith("NEXT:"):
                q = line[5:].strip()
                if q and len(_state["questions"]) < 10:
                    _state["questions"].append(q)


def _finish(topic: str) -> None:
    with _lock:
        findings = list(_state["findings"])
        sources = list(_state["sources"])
        rounds = _state["rounds_done"]
    if findings:
        findings_text = "\n".join(f"- {f}" for f in findings)
        report = _ai(
            f"You spent {rounds} research rounds studying: {topic}.\n"
            "Turn the accumulated findings below into a polished research "
            "report: ## Bottom line (3-4 sentences), ## What I learned "
            "(organized short paragraphs, merge duplicates, resolve "
            "contradictions explicitly), ## Open questions. Markdown.\n\n"
            f"{findings_text}",
            strong=True,
        ) or findings_text
    else:
        report = "The research run produced no usable findings (searches may have been blocked)."

    source_list = "\n".join(f"- {t} -- {u}" for t, u in sources[:15])
    full = f"# Research report: {topic}\n\n{report}\n\n## Sources consulted\n{source_list}\n"

    _REPORTS_DIR.mkdir(exist_ok=True)
    safe = re.sub(r"[^\w\s-]", "", topic).strip().replace(" ", "_")[:50]
    path = _REPORTS_DIR / f"{datetime.datetime.now():%Y%m%d_%H%M}_{safe}.md"
    try:
        path.write_text(full, encoding="utf-8")
    except Exception as e:
        print(f"[research] Couldn't save the report file: {e}")
        path = None

    # Distill the top takeaways into persistent memory so Jarvis KEEPS
    # what it learned across restarts.
    if findings:
        digest = _ai(
            f"Compress this research on '{topic}' into the 3 most useful "
            "one-line takeaways, one per line, no prefixes:\n"
            + "\n".join(findings)
        )
        for line in [l.strip() for l in digest.splitlines() if l.strip()][:3]:
            try:
                memory.remember_fact(f"(researched: {topic}) {line}")
            except Exception:
                pass

    with _lock:
        _state["running"] = False
        _state["report_path"] = str(path) if path else None

    dashboard_bridge.show_text_stage("Research Complete", topic.upper()[:40], full[:3400])
    try:
        import voice
        bottom = report.split("\n\n")[0].replace("## Bottom line", "").replace("#", "").strip()
        voice.speak(f"I've finished researching {topic}. {bottom[:400]}")
    except Exception as e:
        print(f"[research] Couldn't announce completion: {e}")


def _run(topic: str, hours: float) -> None:
    rounds_total = max(4, min(60, int(hours * 12)))
    interval = (hours * 3600) / rounds_total
    with _lock:
        _state["rounds_total"] = rounds_total
    for i in range(rounds_total):
        with _lock:
            if _state["stop_requested"]:
                break
        try:
            _research_round(topic)
        except Exception as e:
            print(f"[research] Round {i + 1} failed: {e}")
        with _lock:
            _state["rounds_done"] = i + 1
            stop = _state["stop_requested"]
        if stop or i == rounds_total - 1:
            break
        time.sleep(interval)
    try:
        _finish(topic)
    except Exception as e:
        print(f"[research] Final synthesis failed: {e}")
        with _lock:
            _state["running"] = False


def start_background_research(topic: str, hours: float = 1.0) -> str:
    """Starts a LONG-RUNNING background research job: Jarvis keeps studying
    the topic on the live web (searching, reading sources, asking itself
    follow-up questions) for the given number of hours while staying fully
    available for normal conversation. When finished it speaks a summary,
    shows the full report, saves it as a markdown file, and remembers the
    key takeaways permanently. Use for "research X and get back to me",
    "spend the afternoon learning about Y", "study this deeply". For a
    quick immediate answer use research_topic instead.

    Args:
        topic: What to study, e.g. "solid state battery breakthroughs".
        hours: How long to keep researching (0.1 to 12). Default 1 hour.
    """
    hours = max(0.1, min(float(hours), 12.0))
    with _lock:
        if _state["running"]:
            return (
                f"I'm already researching '{_state['topic']}' "
                f"(round {_state['rounds_done']}/{_state['rounds_total']}). "
                "Stop it first or wait for it to finish."
            )
        _state.update({
            "running": True, "topic": topic, "started": datetime.datetime.now(),
            "ends": datetime.datetime.now() + datetime.timedelta(hours=hours),
            "rounds_done": 0, "rounds_total": 0, "findings": [], "sources": [],
            "questions": [topic], "report_path": None, "stop_requested": False,
        })
    threading.Thread(target=_run, args=(topic, hours), daemon=True).start()
    eta = (datetime.datetime.now() + datetime.timedelta(hours=hours)).strftime("%I:%M %p").lstrip("0")
    return (
        f"Background research on '{topic}' is underway -- I'll keep studying it "
        f"and report back around {eta}. Ask for a research status update anytime. "
        "Note: I need to stay running the whole time; if Jarvis restarts, the run is lost."
    )


def get_research_status() -> str:
    """Reports on the current or most recent background research job:
    progress, findings so far, and where the saved report is. Call when the
    user asks how the research is going or what Jarvis has learned so far.
    """
    with _lock:
        if _state["topic"] is None:
            return "No background research has been run this session."
        if _state["running"]:
            recent = "\n".join(f"- {f}" for f in _state["findings"][-5:]) or "(nothing solid yet)"
            return (
                f"Still researching '{_state['topic']}' -- round "
                f"{_state['rounds_done']} of {_state['rounds_total']}, "
                f"{len(_state['findings'])} findings from {len(_state['sources'])} sources so far. "
                f"Latest findings:\n{recent}"
            )
        where = f" Full report saved at {_state['report_path']}." if _state["report_path"] else ""
        return (
            f"Research on '{_state['topic']}' is finished -- "
            f"{len(_state['findings'])} findings from {len(_state['sources'])} sources.{where} "
            "The key takeaways are in my long-term memory now."
        )


def stop_background_research() -> str:
    """Stops the running background research job early. It still wraps up
    and reports whatever it learned so far."""
    with _lock:
        if not _state["running"]:
            return "No background research is running."
        _state["stop_requested"] = True
    return "Stopping the research -- I'll wrap up and report what I've learned so far."
