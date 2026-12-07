"""
Local fast-path router -- 2026-07-11 (blueprint Block 18, the local tier).

Block 18 describes a three-tier router: (1) trivial intents answered by local
code with NO API call, (2) ordinary questions -> a fast cheap model, (3)
"write code / analyze this" -> a deep model. Tiers 2 and 3 ALREADY exist in
gemini_client.py (`_ask_fast` and the `_looks_hard` escalation to the strong
model). What was missing -- and what this adds -- is tier 1: a local fast path
that answers the most common trivial asks WITHOUT spending a Gemini request.

This matters right now specifically because the free-tier quota is real (the
strong model is capped at 20 requests/day and was seen 429-ing on the live
run). Every "what time is it" that never touches the API is a request saved
for something that actually needs the model.

DESIGN: deliberately CONSERVATIVE. It only short-circuits on tightly-matched,
unambiguous intents where a canned local answer is strictly correct; anything
with nuance returns None and falls through to the real model. A wrong local
match (answering a subtle question with a canned reply) is a worse failure
than paying for one API call, so the bar to match is high.
"""

import datetime
import re
import time


def _time_answer() -> str:
    now = datetime.datetime.now()
    return "It's " + now.strftime("%I:%M %p").lstrip("0") + "."


def _date_answer() -> str:
    now = datetime.datetime.now()
    return "Today is " + now.strftime("%A, %B ") + str(now.day) + ", " + now.strftime("%Y") + "."


# Tightly-scoped patterns. Each must be specific enough that a canned local
# answer is unambiguously right.
_TIME_RE = re.compile(r"\b(what('?s| is)?\s+the\s+time|what time is it|current time|the time right now)\b")
_DATE_RE = re.compile(r"\b(what('?s| is)?\s+the\s+date|what day is it( today)?|today'?s date|what'?s today'?s date)\b")
_SYS_RE = re.compile(
    r"\b(how'?s (my |the )?(pc|computer|system|laptop|machine)|"
    r"system (diagnostics|status|health)|"
    # 2026-07-15 bug fix: "memory" was in this alternation, so "how's my
    # memory" (a question about Jarvis's remembered facts) returned CPU/RAM
    # stats. "ram" still covers the hardware sense.
    r"(check|run) (a )?diagnostics?|how('?s| is) (my )?(cpu|ram|battery))\b"
)
# 2026-07-15: the daily briefing is a deterministic composite of local
# feeds -- exactly what the no-API-call tier is for.
_BRIEF_RE = re.compile(
    r"\b(brief me|(my |the )?(daily|morning) (briefing|rundown|report)|"
    r"give me (my|the) briefing|what('?s| is) my day look(ing)? like|"
    r"what('?s| is) (going )?on today|run down my day)\b"
)


# 2026-11-14 (live log): "ask claude code to make jarvis's morning briefing
# shorter" matched the briefing pattern and got the briefing read back. A
# request to CHANGE, delegate or schedule something that merely mentions the
# briefing / time / system isn't asking for it -- those go to the model.
_NOT_A_QUESTION_RE = re.compile(
    r"\b(claude|code|make|change|edit|fix|improve|shorten|shorter|longer|rewrite|add|remove|delete|update|"
    r"set ?up|turn (on|off)|disable|enable|schedule|every (day|morning|night)|remind|tell (claude|codex)|ask)\b"
)
# "what time is it in Tokyo" is not the local clock.
_ELSEWHERE_RE = re.compile(r"\b(in|at) (?!the moment\b|this moment\b)[a-z]")


def try_local(prompt: str):
    """Returns a fully-formed answer string if `prompt` is a trivial intent
    that can be answered locally with no API call, or None to let the normal
    Gemini pipeline handle it."""
    if not prompt:
        return None
    p = prompt.lower().strip()
    # 2026-10-11 (eval): "what time is it, and what's on my calendar
    # tomorrow?" got only the time. Compound asks go to the model.
    if len(p.split()) > 6 and re.search(r"\band\b|,|;|\balso\b", p):
        return None

    if _NOT_A_QUESTION_RE.search(p):
        return None
    if _TIME_RE.search(p):
        return None if _ELSEWHERE_RE.search(p.split("time", 1)[-1]) else _time_answer()
    if _DATE_RE.search(p):
        return _date_answer()
    if _SYS_RE.search(p):
        try:
            import sysinfo
            return sysinfo.get_system_diagnostics()
        except Exception:
            return None  # fall through to the model rather than erroring
    if _BRIEF_RE.search(p):
        try:
            import briefing
            return briefing.get_daily_briefing()
        except Exception:
            return None  # fall through to the model rather than erroring
    return None


# ─────────────────────────────────────────────────────────────────────────
# TIER 1: the local model (Ollama) -- 2026-07-16
#
# Until now Ollama only ran from gemini_client._friendly_error, i.e. AFTER
# Gemini had already thrown a quota error. That's insurance, not routing: it
# saved nothing, because every easy "rewrite this" or "what does X mean" still
# spent a Gemini request first. This tier runs the local model PROACTIVELY,
# while Gemini is still healthy, on turns a small local model handles fine.
#
# THE HARD CONSTRAINT: tools are Gemini-only. Gemini's SDK does automatic
# function calling off the Python docstrings in _TOOLS; the Ollama path has no
# tools at all (its own system prompt says so). So a turn may only be routed
# here if it CANNOT need a tool. Getting that wrong is the expensive failure --
# Jarvis would chat pleasantly instead of actually opening the app -- so the
# gate is deliberately paranoid:
#   1. a broad veto on anything hinting at an action, personal data, or system
#      state (cheap to be wrong: it just falls through to Gemini, as today),
#   2. a narrow allowlist of self-contained language/chitchat tasks,
#   3. hard questions always go to Gemini (a 3B model shouldn't take "analyze"),
#   4. energy-aware widening: as the Gemini daily budget drains, the local tier
#      accepts more, so JARVIS degrades gracefully instead of hitting a wall.
# ─────────────────────────────────────────────────────────────────────────

# (1) Veto -- anything that smells like it needs a tool, personal data, or
# machine state. Broad on purpose: a false veto costs one Gemini call (status
# quo), a false ACCEPT costs a task silently not happening.
_TOOLY_RE = re.compile(
    r"\b(open|launch|start|run|execute|close|quit|kill|shut ?down|restart|lock|sleep)\b"
    r"|\b(e-?mail|gmail|inbox|send|reply|draft|message)\b"
    r"|\b(calendar|schedule|meeting|event|appointment|due|assignment)\b"
    r"|\b(remind|reminder|timer|alarm)\b"
    r"|\b(file|folder|directory|save|delete|download|install)\b"
    r"|\b(search|google|look up|web|news|headline|weather|stock|price|market)\b"
    r"|\b(screen|camera|webcam|screenshot|show me|display)\b"
    r"|\b(click|type|cursor|mouse|keyboard|scroll|press)\b"
    r"|\b(volume|mute|music|play|pause|song|video|youtube)\b"
    r"|\b(clipboard|copy|paste)\b"
    r"|\b(dashboard|widget|map|kiosk|taskbar|window)\b"
    r"|\b(remember|recall|forget|memor(y|ise|ize))\b"
    r"|\b(cpu|ram|disk|battery|diagnostics)\b"
    r"|\bmy\b"          # possessive almost always means personal data/context
)

# (2) Allowlist -- self-contained tasks needing no tools and no user data.
_CHITCHAT_RE = re.compile(
    r"^(hi|hey|hello|yo|good (morning|afternoon|evening)|thanks|thank you|"
    r"cheers|ok|okay|cool|got it|never ?mind)\b"
    r"|\bhow are you\b|\bwho are you\b|\bwhat can you do\b|\bare you (there|awake|online)\b"
)
_LANGUAGE_RE = re.compile(
    r"\b(define|definition of|what does .+ mean|meaning of|synonym|antonym|"
    r"how do you spell|spelling of)\b"
    r"|\b(translate|in (spanish|french|german|hindi|japanese|italian|portuguese|chinese))\b"
    r"|\b(rephrase|rewrite|reword|shorten|make (this|it) (shorter|sound|more|less)|"
    r"fix the grammar|grammar check|proofread)\b"
)

# Below this fraction of the daily Gemini budget, the local tier widens to take
# any short, tool-free, non-hard turn -- conserving what's left for work that
# genuinely needs the cloud model.
_LOW_ENERGY = 0.25

_avail_cache = {"ok": None, "at": 0.0}
_AVAIL_TTL = 60.0  # don't re-probe Ollama on every single eligible turn


def gemini_energy() -> float:
    """Fraction of today's Gemini request budget still unspent: 1.0 fresh,
    0.0 exhausted. Returns 1.0 if usage can't be read -- unknown state should
    never silently change routing behavior."""
    try:
        import config
        import usage_tracker
        used = len(usage_tracker._usage_since(24 * 3600))
        limit = max(1, int(getattr(config, "GEMINI_RPD_LIMIT", 1000)))
        return max(0.0, 1.0 - (used / limit))
    except Exception:
        return 1.0


def chat_model_ready() -> bool:
    """True only if the configured OLLAMA_MODEL *chat* model is actually pulled.
    2026-07-21 live-run fix: a running Ollama with only an embed model pulled
    (nomic-embed-text) still 404s on /api/generate, which spammed the console
    and made the free tier + critic silently 404 every eligible turn. Checking
    /api/tags for the model name means we cleanly skip local generation (and
    stay on Gemini) until `ollama pull <model>` is done."""
    try:
        import json
        import urllib.request
        import config
        url = getattr(config, "OLLAMA_URL", "http://localhost:11434").rstrip("/")
        model = getattr(config, "OLLAMA_MODEL", "llama3.2")
        with urllib.request.urlopen(f"{url}/api/tags", timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        names = [m.get("name", "") for m in data.get("models", [])]
        # 2026-10-08: any pulled chat model will do (providers.ollama picks it).
        return any(n and "embed" not in n.lower() for n in names)
    except Exception:
        return False


def _ollama_ready() -> bool:
    """Cached probe: Ollama up AND the chat model pulled. Cached for _AVAIL_TTL
    so the /api/tags check isn't paid on every eligible turn."""
    now = time.time()
    if _avail_cache["ok"] is not None and (now - _avail_cache["at"]) < _AVAIL_TTL:
        return bool(_avail_cache["ok"])
    ok = chat_model_ready()
    _avail_cache["ok"], _avail_cache["at"] = ok, now
    return ok


def needs_tools(prompt: str) -> bool:
    """True if the prompt shows any sign of needing a tool, personal data, or
    machine state -- i.e. it must stay on Gemini."""
    return bool(_TOOLY_RE.search(prompt.lower()))


def suits_local_model(prompt: str, is_hard: bool = False) -> bool:
    """Whether this turn can safely be answered by the local, tool-free model."""
    p = prompt.lower().strip()
    if is_hard or needs_tools(p):
        return False
    if _CHITCHAT_RE.search(p) or _LANGUAGE_RE.search(p):
        return True
    # Running low on cloud budget: take anything tool-free and reasonably short.
    if gemini_energy() < _LOW_ENERGY and len(p.split()) <= 40:
        return True
    return False


# 2026-10-23 (latency): Groq answers in ~0.8 s vs ~1.5-10 s on Gemini, so
# self-contained questions go there too -- general knowledge, explanations,
# definitions, math, advice. Never anything that needs a tool, the user's own
# data, or live information (those keep the tool-using path).
_LIVE_RE = re.compile(
    r"\b(today|tonight|tomorrow|yesterday|this (week|weekend|month|year)|right now|now|currently|"
    r"current|latest|recent|newest|score|won|winner|price|cost|news|update|20[2-9]\d)\b")
_QUESTION_RE = re.compile(
    r"^(what|who|whom|whose|when|where|why|how|which|explain|define|describe|summari[sz]e|"
    r"is|are|was|were|can|could|should|would|will|does|do|did|tell me|give me|teach me|help me understand|"
    r"compare|calculate|solve|convert|translate|write a (poem|haiku|joke|short)|suggest|recommend)\b")


def suits_fast_lane(prompt: str) -> bool:
    p = (prompt or "").lower().strip()
    if not p or len(p.split()) > 40 or needs_tools(p) or _LIVE_RE.search(p):
        return False
    if _TIME_RE.search(p) or _DATE_RE.search(p) or re.search(r"\b(time|date|day|weather|remind)\b", p):
        return False
    try:
        import gemini_client
        if gemini_client._is_screen_task(p) or gemini_client._CODING_RE.search(p):
            return False
    except Exception:
        pass
    if _CHITCHAT_RE.search(p) or _LANGUAGE_RE.search(p):
        return True
    if re.search(r"\b(my|mine|i|i'm|me)\b", p):
        return False  # personal questions need memory/context
    return bool(_QUESTION_RE.search(p))


def _recent_context(limit: int = 4) -> str:
    """A few recent turns so the local model can follow "make it shorter" and
    similar references -- generate_text() is otherwise stateless."""
    try:
        import conversation_log
        turns = conversation_log.recent_turns()[-limit:]
        if not turns:
            return ""
        lines = [("User: " if role == "user" else "You: ") + text for role, text in turns]
        return "Recent conversation:\n" + "\n".join(lines) + "\n\n"
    except Exception:
        return ""


def try_local_model(prompt: str, is_hard: bool = False):
    """Returns a local-model answer for an easy, tool-free turn, or None to let
    the Gemini pipeline handle it. Never raises."""
    if not prompt:
        return None
    # 2026-10-12: Groq fast lane first (about 1 s); the local model only if
    # Groq is off or busy and the local model is viable.
    if suits_fast_lane(prompt):
        try:
            import fast_lane
            quick = fast_lane.answer(prompt)
            if quick:
                print(f"[router] Fast lane ({fast_lane.model()}) answered.")
                return quick
        except Exception:
            pass
    if not suits_local_model(prompt, is_hard):
        return None
    if not _ollama_ready():
        return None
    try:
        import escalate
        if not escalate.local_model_viable():
            return None
    except Exception:
        escalate = None
    import time as _time
    started = _time.time()
    try:
        from providers.ollama import generate_text
        reply = generate_text(_recent_context() + "User: " + prompt)
    except Exception:
        reply = None  # any local failure -> fall through to Gemini
    if escalate is not None:
        escalate._record(bool(reply), _time.time() - started)
    return reply
