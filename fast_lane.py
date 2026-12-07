"""Groq fast lane for quick, tool-free chat (2026-10-12).

The eval showed simple chit-chat taking 8 s on Gemini and 20-50 s on the
local model. Groq answers in about a second, so short conversational and
language turns ("hey", "thanks", "what does X mean", "rewrite this") go here
first. Anything that might need a tool never reaches this lane (router.py's
veto decides that). Off automatically when GROQ_API_KEY is missing.

Groq's free tier is small (about 8K tokens/minute), so the prompt is kept
compact and a 429 benches the lane for a minute.
"""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
URL = "https://api.groq.com/openai/v1/chat/completions"
_THINK = re.compile(r"<think>.*?</think>", re.S)
_benched_until = 0.0
_persona_cache: str | None = None


def model() -> str:
    return os.getenv("GROQ_FAST_MODEL", "").strip() or "openai/gpt-oss-120b"


def enabled() -> bool:
    return bool(os.getenv("GROQ_API_KEY", "").strip()) and os.getenv("FAST_LANE", "on").lower() != "off" \
        and time.time() >= _benched_until


def _persona() -> str:
    global _persona_cache
    if _persona_cache is None:
        parts = []
        for rel in ("prompts/identity.md", "prompts/voice_style.md", "prompts/conversation.md", "profile/about_me.md"):
            try:
                parts.append((ROOT / rel).read_text(encoding="utf-8").strip())
            except OSError:
                pass
        try:
            from prompts.loader import _self_knowledge
            parts.append(_self_knowledge())
        except Exception:
            pass
        parts.append("Fast-reply mode: you have NO tools right now. Answer conversationally and briefly. "
                     "Never claim to have done anything on the computer.")
        _persona_cache = "\n\n".join(parts)[:9000]
    return _persona_cache


def _history(limit: int = 4) -> list[dict]:
    try:
        import conversation_log
        turns = conversation_log.recent_turns()[-limit:]
    except Exception:
        return []
    return [{"role": "assistant" if r in ("model", "assistant") else "user", "content": str(t)[:1200]}
            for r, t in turns if t]


def answer(prompt: str, *, post=None, timeout: float = 8.0) -> str | None:
    """A quick reply from Groq, or None to fall through to the normal path."""
    global _benched_until
    if not enabled() or not (prompt or "").strip():
        return None
    if post is None:
        import requests
        post = requests.post
    payload = {
        "model": model(),
        "messages": [{"role": "system", "content": _persona()}, *_history(), {"role": "user", "content": prompt}],
        "max_tokens": 400,
        "temperature": 0.6,
    }
    if "gpt-oss" in payload["model"]:
        payload["reasoning_effort"] = "low"
    headers = {"Authorization": f"Bearer {os.getenv('GROQ_API_KEY', '').strip()}", "Content-Type": "application/json"}
    headers["User-Agent"] = "jarvis/1.0"
    try:
        r = post(URL, headers=headers, json=payload, timeout=timeout)
        if getattr(r, "status_code", 200) == 400 and "reasoning_effort" in payload:
            payload.pop("reasoning_effort")
            r = post(URL, headers=headers, json=payload, timeout=timeout)
        code = getattr(r, "status_code", 200)
        if code == 429:
            _benched_until = time.time() + 60
            return None
        if code >= 400:
            _benched_until = time.time() + 300
            print(f"[fast_lane] Groq refused ({code}); off for 5 minutes.")
            return None
        text = ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    except Exception as exc:
        print(f"[fast_lane] Groq unavailable ({exc}).")
        _benched_until = time.time() + 60
        return None
    text = _THINK.sub("", text).strip()
    # This lane can't act, so a tacked-on "Done." / "On it." is always false
    # (seen 10-25: "I'm JARVIS, your local Windows AI aide. Done.").
    text = _FAKE_DONE.sub("", text).strip()
    return text or None


_FAKE_DONE = re.compile(r"(?:^|(?<=[.!?]))\s*(?:done|all done|on it|sorted|handled|all set)[.!]?\s*$", re.I)


def complete(prompt: str, *, system: str = "", max_tokens: int = 300, post=None,
             timeout: float = 15.0) -> str | None:
    """Plain completion (no persona/history) for background jobs such as
    memory consolidation. None when Groq is unavailable."""
    global _benched_until
    if not enabled():
        return None
    if post is None:
        import requests
        post = requests.post
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    payload = {"model": model(), "messages": messages, "max_tokens": max_tokens, "temperature": 0.2}
    if "gpt-oss" in payload["model"]:
        payload["reasoning_effort"] = "low"
    headers = {"Authorization": f"Bearer {os.getenv('GROQ_API_KEY', '').strip()}",
               "Content-Type": "application/json", "User-Agent": "jarvis/1.0"}
    try:
        r = post(URL, headers=headers, json=payload, timeout=timeout)
        if getattr(r, "status_code", 200) == 429:
            _benched_until = time.time() + 60
            return None
        if getattr(r, "status_code", 200) >= 400:
            return None
        text = ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    except Exception:
        return None
    return _THINK.sub("", text).strip() or None
