"""Jarvis as the manager, other free AIs as specialists (2026-11-07).

Gemini stays in charge of the conversation and the tools. Heavy *text* jobs
-- research synthesis, long writing, summaries, the nightly sleep review --
go to whichever free specialist is best for that job and has quota left, so
Gemini's free requests are spent on running Jarvis, not on long essays.

    research / writing / review : NVIDIA (Kimi), OpenRouter, Cerebras, Mistral
    quick                       : Groq, Cerebras (fastest)
    (coding goes to Claude Code -- see claude_worker.py)

Every specialist is an OpenAI-compatible free API from free_brain.PRESETS; a
provider without a key is skipped, one that refuses is put on cooldown, and
Gemini is the last resort so a job never just fails.
"""
from __future__ import annotations

import os
import re
import threading
import time

ROLE_ORDER = {
    "research": ("nvidia", "openrouter", "cerebras", "mistral", "groq"),
    "writing": ("nvidia", "mistral", "openrouter", "cerebras", "groq"),
    "review": ("cerebras", "nvidia", "groq", "openrouter", "mistral"),
    "quick": ("groq", "cerebras", "nvidia"),
}
_THINK = re.compile(r"<think>.*?</think>", re.S)


def _providers(role: str):
    import free_brain
    order = os.getenv(f"SPECIALIST_{role.upper()}", "").strip()
    names = [n.strip() for n in order.split(",") if n.strip()] if order else list(ROLE_ORDER.get(role, ROLE_ORDER["writing"]))
    by_name = {p.name: p for p in free_brain.available()}
    return [by_name[n] for n in names if n in by_name]


def _chat(provider, prompt: str, system: str, max_tokens: int, timeout: float) -> str:
    import requests
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    body = {"model": provider.model, "messages": messages, "max_tokens": max_tokens, "temperature": 0.3}
    headers = {"Authorization": f"Bearer {provider.api_key}", "Content-Type": "application/json",
               "User-Agent": "jarvis/1.0", **dict(provider.extra_headers)}
    r = requests.post(f"{provider.base_url}/chat/completions", json=body, headers=headers, timeout=timeout)
    if r.status_code >= 400:
        raise RuntimeError(f"{r.status_code} {provider.name}: {r.text[:200]}")
    text = ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    return _THINK.sub("", text).strip()


def _gemini(prompt: str, system: str) -> str:
    import genai_factory
    import config
    from google.genai import types
    client = genai_factory.make_client(60.0)
    cfg = types.GenerateContentConfig(system_instruction=system) if system else None
    resp = client.models.generate_content(model=config.GEMINI_FAST_MODEL, contents=prompt, config=cfg)
    return (resp.text or "").strip()


def ask(role: str, prompt: str, *, system: str = "", max_tokens: int = 1500,
        timeout: float = 90.0, allow_gemini: bool = True) -> tuple[str, str]:
    """Run one job on the best available specialist. Returns (text, who)."""
    import free_brain
    errors = []
    for provider in _providers(role):
        try:
            text = _chat(provider, prompt, system, max_tokens, timeout)
            if text:
                return text, f"{provider.name}:{provider.model}"
        except Exception as exc:
            errors.append(f"{provider.name}: {str(exc)[:80]}")
            try:
                free_brain.mark_failure(provider.name, exc)
            except Exception:
                pass
    if allow_gemini:
        try:
            text = _gemini(prompt, system)
            if text:
                return text, "gemini (fallback)"
        except Exception as exc:
            errors.append(f"gemini: {str(exc)[:80]}")
    raise RuntimeError("no specialist could take the job: " + "; ".join(errors))


def has_citations(text: str, n_sources: int) -> bool:
    """A research brief must cite at least one of the sources it was given."""
    cited = {int(m) for m in re.findall(r"\[(\d{1,2})\]", text or "")}
    return any(1 <= c <= n_sources for c in cited)


# ---------------------------------------------------------------- research

_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()


def _gather(topic: str, limit: int = 5):
    import requests
    from webtools import _search_urls, _strip_html, _UA
    collected = []
    for title, url in _search_urls(topic, limit=limit * 2):
        if len(collected) >= limit:
            break
        try:
            resp = requests.get(url, headers=_UA, timeout=12)
            resp.raise_for_status()
            text = _strip_html(resp.text)[:3500]
            if len(text) > 800:  # JS-only pages strip to a few hundred chars of menus
                collected.append((title, url, text))
        except Exception:
            continue
    return collected


def research_brief(topic: str, focus: str = "") -> dict:
    """Search, read, and have a specialist write a cited brief. Synchronous."""
    sources = _gather(topic)
    if not sources:
        return {"ok": False, "message": "I couldn't find or read any sources for that."}
    excerpts = "\n\n".join(f"SOURCE [{i + 1}]: {t}\nURL: {u}\n{x}" for i, (t, u, x) in enumerate(sources))
    prompt = (
        f"Research topic: {topic}." + (f" Focus: {focus}." if focus else "")
        + "\nUsing ONLY the sources below, write a tight brief: 1) Bottom line (2-3 sentences); "
        "2) Key findings as short paragraphs; 3) What's uncertain. Cite sources inline as [1], [2]. "
        "Never invent facts or sources.\n\n" + excerpts
    )
    brief, who = ask("research", prompt, max_tokens=1800)
    if not has_citations(brief, len(sources)):
        # The manager checks the specialist's work: no citations, one retry.
        brief, who = ask("research", prompt + "\n\nYour last answer had no [n] citations. Cite every claim.",
                         max_tokens=1800)
    source_list = "\n".join(f"[{i + 1}] {t} -- {u}" for i, (t, u, _) in enumerate(sources))
    return {"ok": True, "brief": brief, "sources": source_list, "by": who,
            "cited": has_citations(brief, len(sources))}


def _notify(text: str) -> None:
    print(f"[specialists] {text[:200]}")
    try:
        import telegram_channel
        telegram_channel.notify(text[:3900])
    except Exception:
        pass


def _run_research_job(job_id: str, topic: str, focus: str) -> None:
    started = time.time()
    try:
        result = research_brief(topic, focus)
    except Exception as exc:
        result = {"ok": False, "message": f"Research failed: {exc}"}
    with _jobs_lock:
        _jobs[job_id].update(result, done=True, seconds=round(time.time() - started))
    if result.get("ok"):
        try:
            import dashboard_bridge
            dashboard_bridge.show_text_stage("Research", topic.upper()[:40],
                                             f"{result['brief']}\n\nSOURCES\n{result['sources']}")
        except Exception:
            pass
        _notify(f"Research done: {topic}\n\n{result['brief']}\n\nSources:\n{result['sources']}")
    else:
        _notify(f"Research on '{topic}' didn't work: {result.get('message')}")


def delegate_research(topic: str, focus: str = "") -> dict:
    """Hand a research job to a specialist AI in the background. Use for
    'research X', 'look into X', 'find out about X' when the user doesn't need
    the answer this second. You'll get the brief on the dashboard and Telegram.

    Args:
        topic: What to research, in the user's words with any details.
        focus: Optional angle to prioritise.
    """
    topic = (topic or "").strip()
    if len(topic) < 3:
        return {"status": "needs_user", "message": "What should I research?"}
    job_id = f"r{int(time.time())}"
    with _jobs_lock:
        _jobs[job_id] = {"topic": topic, "done": False, "started": time.time()}
    threading.Thread(target=_run_research_job, args=(job_id, topic, focus), daemon=True,
                     name=f"research-{job_id}").start()
    return {"status": "ok", "job": job_id,
            "message": f"A research specialist is on it. I'll send the brief to the dashboard and Telegram when it's done."}


def specialist_jobs() -> dict:
    """Status of background specialist jobs (research etc.)."""
    with _jobs_lock:
        jobs = [dict(v, id=k) for k, v in sorted(_jobs.items())][-10:]
    if not jobs:
        return {"status": "ok", "message": "No specialist jobs yet."}
    lines = [f"{j['topic'][:60]}: " + ("done" if j.get("done") else "working") for j in jobs]
    return {"status": "ok", "message": "; ".join(lines), "jobs": jobs}
