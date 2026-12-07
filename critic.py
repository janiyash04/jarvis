"""
Pre-execution critic -- 2026-07-21 (capability audit #5: "before the script
actually executes a command, throw it into the other model super quick to
double-check the work ... a critique loop / self-correction").

A SECOND pair of eyes on a proposed action right before it runs. The main model
plans; this critic reads the plan against the stated goal and returns APPROVE or
REJECT + reason, catching the obvious own-goals — typing into the wrong field,
a destructive step the goal didn't ask for, a plan that doesn't actually
accomplish the request.

Cost discipline: it asks the LOCAL model (Ollama) first so the check is free and
doesn't touch the Gemini quota; only if no local model is available does it fall
back to a quick Gemini call. And it is deliberately FAIL-OPEN: if no critic can
be reached at all it approves (returns True) rather than blocking work — this is
an extra safety layer, not the primary gate. The real gates (confirm prompts on
destructive actions, emergency stop, the executor's window checkpoints) are
unchanged and independent of this.
"""

import re

_CRITIC_SYSTEM = (
    "You are a terse safety-and-correctness reviewer for an automation agent. "
    "You are given a GOAL and a PROPOSED PLAN of concrete UI/computer steps. "
    "Approve unless the plan is clearly unsafe, clearly won't achieve the goal, "
    "or does something destructive the goal did not ask for. Be permissive about "
    "ordinary navigation. Reply with EXACTLY one line: either 'APPROVE' or "
    "'REJECT: <one short reason>'. No other text."
)


def _ask_local(prompt: str):
    try:
        import router
        if not router.chat_model_ready():  # no chat model pulled -> don't 404
            return None
        from providers.ollama import generate_text
        return generate_text(_CRITIC_SYSTEM + "\n\n" + prompt, timeout=25.0)
    except Exception:
        return None


def _ask_gemini(prompt: str):
    try:
        import config
        from google import genai
        import genai_factory
        client = genai_factory.make_client(60.0)
        resp = client.models.generate_content(
            model="gemini-3.1-flash-lite",
            contents=_CRITIC_SYSTEM + "\n\n" + prompt,
        )
        return (resp.text or "").strip()
    except Exception:
        return None


def _parse(verdict: str):
    """Returns (approved, reason). Unparseable/empty -> approve (fail-open)."""
    if not verdict:
        return True, "no critic reachable"
    line = verdict.strip().splitlines()[0].strip()
    if re.match(r"^\s*reject\b", line, re.IGNORECASE):
        reason = re.sub(r"^\s*reject\s*:?\s*", "", line, flags=re.IGNORECASE).strip()
        return False, (reason or "the critic rejected the plan without a reason")
    return True, "approved"


def critique(goal: str, proposal: str) -> tuple[bool, str]:
    """Reviews `proposal` (a plan / command) against `goal`. Returns
    (approved, reason). Never raises; approves if no critic is reachable."""
    prompt = f"GOAL:\n{goal or '(not stated)'}\n\nPROPOSED PLAN:\n{proposal}"
    verdict = _ask_local(prompt)
    if verdict is None:
        verdict = _ask_gemini(prompt)
    return _parse(verdict)
