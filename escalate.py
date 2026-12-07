"""Local-first quick commands with a verify-then-escalate loop (2026-10-11).

Short, everyday commands ("open spotify", "pause the music", "volume to 30")
are handed to the local Ollama model WITH a restricted set of safe tools,
through the exact same grounded turn as the cloud models (same gateway,
ledger and truthfulness guard). The local answer is only accepted when the
execution ledger proves the work happened:

    local model acts -> ledger checked -> accepted
                                       -> otherwise escalate to the cloud,
                                          telling it what already happened
                                          so nothing runs twice

The tier tunes itself: if the local model is slow or keeps failing
verification, it is benched for a while so it never makes Jarvis slower.
Configure with LOCAL_FIRST (auto/on/off), LOCAL_FIRST_TIMEOUT and
LOCAL_FIRST_MAX_SECONDS in .env.
"""

from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass

# -- which prompts qualify -------------------------------------------------

_QUICK_VERBS = (
    "open", "launch", "start", "close", "quit", "exit", "minimize", "maximize",
    "play", "pause", "resume", "stop", "skip", "next", "previous", "mute", "unmute",
    "volume", "turn up", "turn down", "louder", "quieter", "set a timer",
    "set timer", "remind me", "set a reminder", "add a task", "add task",
    "lock", "screenshot", "take a screenshot", "show me", "go to", "switch to",
    "brightness",
)
# Anything that needs reading the screen, personal accounts, judgment or
# research stays with the cloud models.
_CLOUD_ONLY = (
    "email", "gmail", "inbox", "calendar", "meeting", "send", "message", "text ",
    "telegram", "delete", "remove", "uninstall", "shutdown", "shut down",
    "restart", "install", "buy", "pay", "password", "why", "how ", "explain",
    "research", "summar", "write", "draft", "compare", "click", "type ",
    "on my screen", "on the screen", "fill", "scroll", "and then", " then ",
)

_SAFE_EFFECTS = {"none", "internal", "local"}
_EXCLUDED_TOOLS = {"computer.operate", "computer.stop", "screen.send_to_phone",
                   "screen.stream_to_phone"}

LOCAL_SYSTEM_PROMPT = (
    "/no_think\n"
    "You are JARVIS, a concise desktop assistant on the user's Windows PC. "
    "Carry out the user's command by calling exactly the tool(s) needed, then "
    "reply in one short sentence. Never claim something happened unless a "
    "tool result says it did. If no tool fits, reply exactly: ESCALATE"
)


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


def memory_pressure() -> float:
    """Fraction of physical RAM in use (0-1), or 0.0 if unknown."""
    if os.name != "nt":
        return 0.0
    try:
        import ctypes

        class _MemStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        status = _MemStatus()
        status.dwLength = ctypes.sizeof(_MemStatus)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
        return status.dwMemoryLoad / 100.0
    except Exception:
        return 0.0


def local_model_viable() -> bool:
    """2026-10-11 (eval): with RAM at 92% the 8B model took 20-60 s and timed
    out, making simple turns 3x slower than the cloud. Skip local tiers when
    memory is tight or the model has been benched for slowness."""
    if mode() == "off":
        return False
    if mode() == "on":
        return not benched()
    if benched():
        return False
    limit = _env_float("LOCAL_FIRST_MAX_RAM", 0.85)
    return memory_pressure() < limit


def mode() -> str:
    value = (os.getenv("LOCAL_FIRST", "auto") or "auto").strip().lower()
    return value if value in ("auto", "on", "off") else "auto"


def is_quick_command(prompt: str) -> bool:
    text = " " + (prompt or "").lower().strip().rstrip("?.!") + " "
    words = text.split()
    if not words or len(words) > 12:
        return False
    if any(marker in text for marker in _CLOUD_ONLY):
        return False
    # 2026-10-11 (eval): "did you open spotify?" matched "open" and went to
    # the local model. Only imperatives count: the verb must lead, after an
    # optional "jarvis" / "please" / "can you".
    rest = re.sub(r"^\s*(hey\s+)?(jarvis[,\s]+)?(please\s+|can you\s+|could you\s+)?", "", text).strip()
    return any(rest == v or rest.startswith(v + " ") for v in _QUICK_VERBS)


# -- self-tuning health ----------------------------------------------------

_lock = threading.Lock()
_benched_until = 0.0
_recent: list[tuple[bool, float]] = []  # (accepted, seconds)


def _record(accepted: bool, seconds: float, now: float | None = None) -> None:
    global _benched_until
    now = time.time() if now is None else now
    with _lock:
        _recent.append((accepted, seconds))
        del _recent[:-6]
        slow_limit = _env_float("LOCAL_FIRST_MAX_SECONDS", 12.0)
        slow = [s for _, s in _recent[-3:]]
        if len(slow) == 3 and sorted(slow)[1] > slow_limit:
            _benched_until = now + 30 * 60
            print(f"[escalate] Local model is too slow (median {sorted(slow)[1]:.0f}s) -- "
                  "sending quick commands to the cloud for 30 minutes.")
            _recent.clear()
        elif len(_recent) >= 4 and sum(1 for ok, _ in _recent[-4:] if not ok) >= 3:
            _benched_until = now + 15 * 60
            print("[escalate] Local model keeps failing verification -- benched for 15 minutes.")
            _recent.clear()


def benched(now: float | None = None) -> bool:
    now = time.time() if now is None else now
    return now < _benched_until


def reset() -> None:
    global _benched_until
    with _lock:
        _benched_until = 0.0
        _recent.clear()


# -- verification ----------------------------------------------------------

@dataclass
class LocalOutcome:
    text: str | None          # accepted reply, or None to escalate
    note: str = ""            # what already happened, for the cloud model
    reason: str = ""


def _state(record) -> str:
    state = getattr(record, "state", "")
    return str(getattr(state, "value", state))


def verify(result) -> LocalOutcome:
    """The verify loop's judgment on one local turn."""
    loop = getattr(result, "loop", None)
    if getattr(result, "provider_failed", False):
        return LocalOutcome(None, reason="local model failed")
    stopped = getattr(loop, "stopped_because", "model_finished") if loop else "model_finished"
    ledger = getattr(result, "ledger", None)
    records = list(ledger.records()) if ledger is not None else []
    done = [r for r in records if getattr(r, "proves_completion", False)]
    failed = [r for r in records if getattr(getattr(r, "state", None), "is_unsuccessful", False)]

    note = ""
    if records:
        parts = [f"{r.tool_name} ({_state(r)})" for r in records]
        note = ("[A quick local attempt already ran: " + ", ".join(parts) +
                ". Do NOT repeat anything that succeeded; finish or fix the rest.]")

    text = (getattr(result, "text", "") or "").strip()
    guard = getattr(result, "guard", None)
    if stopped != "model_finished":
        return LocalOutcome(None, note, f"stopped: {stopped}")
    if not records:
        return LocalOutcome(None, note, "no tool was used")
    if failed:
        return LocalOutcome(None, note, "a tool failed")
    if not done:
        return LocalOutcome(None, note, "nothing proved completion")
    if guard is not None and getattr(guard, "modified", False):
        return LocalOutcome(None, note, "truthfulness guard rewrote the reply")
    if not text or "ESCALATE" in text:
        return LocalOutcome(None, note, "model asked to escalate")
    return LocalOutcome(text, note, "verified")


# -- the local client ------------------------------------------------------

def _local_provider():
    import free_brain
    from providers.ollama import provider as ollama

    ok, _ = ollama.ollama_available(timeout=0.5)
    if not ok:
        return None
    url, model = ollama._settings()
    if not model or "embed" in model:
        return None
    return free_brain.FreeProvider(
        "ollama", url.rstrip("/") + "/v1", "OLLAMA_API_KEY", model,
        tool_token_budget=1200, history_turns=2,
    )


def _make_client(provider, timeout: float):
    import free_brain
    from agent import catalog

    class _SafeLocalClient(free_brain.OpenAICompatModelClient):
        def send(self, prompt, *, tool_results=(), tools=()):
            allowed = []
            for tool in tools:
                spec = catalog.get(str(tool.get("name", "")))
                if spec is None or spec.name in _EXCLUDED_TOOLS or spec.requires_confirmation:
                    continue
                if str(getattr(spec.side_effect, "value", spec.side_effect)) not in _SAFE_EFFECTS:
                    continue
                allowed.append(tool)
            return super().send(prompt, tool_results=tool_results, tools=allowed)

    return _SafeLocalClient(
        provider,
        system_instruction=LOCAL_SYSTEM_PROMPT,
        history=free_brain.history(provider.history_turns),
        timeout_seconds=timeout,
    )


def try_local_command(prompt: str, run_turn) -> LocalOutcome:
    """Try a quick command on the local model. ``run_turn`` is
    gemini_client._run_turn (injected to avoid an import cycle)."""
    if mode() == "off" or not is_quick_command(prompt) or not local_model_viable():
        return LocalOutcome(None, reason="not eligible")
    try:
        provider = _local_provider()
    except Exception as exc:
        return LocalOutcome(None, reason=f"ollama unavailable: {exc}")
    if provider is None:
        return LocalOutcome(None, reason="ollama not running")

    started = time.time()
    timeout = _env_float("LOCAL_FIRST_TIMEOUT", 20.0)
    try:
        result = run_turn(prompt, provider.model, client=_make_client(provider, timeout))
        outcome = verify(result)
    except Exception as exc:
        outcome = LocalOutcome(None, reason=f"local error: {exc}")
    seconds = time.time() - started
    _record(outcome.text is not None, seconds)
    if outcome.text is not None:
        print(f"[escalate] Local {provider.model} handled it in {seconds:.1f}s (verified).")
    else:
        print(f"[escalate] Local attempt not accepted ({outcome.reason}, {seconds:.1f}s) -- escalating to the cloud.")
    return outcome
