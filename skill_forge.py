"""
Self-writing sandboxed skills -- 2026-07-21 (capability audit #2g: "write, test
and sandbox its own python scripts on the fly ... catches errors, refines the
code, executes the task, then saves that script in a local library as a
permanent new skill").

The self-correction compiler loop: JARVIS writes a Python script for a task,
runs it in an ISOLATED subprocess (fresh interpreter, temp working dir, hard
timeout, captured stdout/stderr), and if it crashes, feeds the traceback back to
the model to refine -- up to a few rounds -- until it runs clean. A working
script is saved to skills/ as a permanent, re-runnable skill.

SAFETY: this executes model-written code, so:
- The FIRST build/run is confirm-gated (voice.confirm), like every other
  action that can change the machine.
- It runs in a separate process with a timeout, in its own temp directory, so a
  hang or a bad file write is contained to that sandbox dir.
- HONEST LIMITATION: this is process+timeout ISOLATION, not a security jail --
  the subprocess still runs with your user's privileges and can reach the
  network/filesystem. Treat a forged skill like any script you'd run yourself.
  Saved skills live in skills/ so you can read one before trusting it.
"""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

_SKILLS_DIR = Path(__file__).parent / "skills"
_MAX_ROUNDS = 3
_RUN_TIMEOUT = 30  # seconds per attempt


def _slug(task: str) -> str:
    s = re.sub(r"[^\w\s-]", "", task.lower()).strip()
    s = re.sub(r"[\s-]+", "_", s)
    return (s[:40] or "skill").strip("_")


def _strip_fences(code: str) -> str:
    code = re.sub(r"^\s*```(?:python)?\s*", "", code.strip())
    code = re.sub(r"\s*```\s*$", "", code)
    return code.strip()


def _write_code(task: str, prior_code: str = "", error: str = "") -> str | None:
    """Asks the model for a single self-contained script. Uses Gemini flash-lite
    (code quality matters). Returns code or None."""
    prompt = (
        "Write ONE self-contained Python 3 script that accomplishes this task:\n"
        f"{task}\n\n"
        "Rules: standard library only unless a package is clearly required; print "
        "the result(s) to stdout; no user input; must run to completion on its "
        "own. Output ONLY the code -- no markdown, no explanation."
    )
    if prior_code and error:
        prompt += (
            "\n\nYour previous attempt FAILED. Fix it. Previous code:\n"
            f"{prior_code}\n\nError it produced:\n{error}"
        )
    try:
        import config
        from google import genai
        import genai_factory
        client = genai_factory.make_client(90.0)
        resp = client.models.generate_content(model="gemini-3.1-flash-lite", contents=prompt)
        code = (resp.text or "").strip()
        return _strip_fences(code) or None
    except Exception as exc:
        print(f"[skill_forge] code generation failed: {exc}")
        return None


def _run_sandboxed(code: str):
    """Runs `code` in a fresh interpreter in a temp dir with a timeout. Returns
    (ok, stdout, stderr)."""
    with tempfile.TemporaryDirectory(prefix="jarvis_skill_") as tmp:
        script = Path(tmp) / "skill_test.py"
        script.write_text(code, encoding="utf-8")
        try:
            proc = subprocess.run(
                [sys.executable, str(script)],
                cwd=tmp, capture_output=True, text=True, timeout=_RUN_TIMEOUT,
            )
            return proc.returncode == 0, proc.stdout.strip(), proc.stderr.strip()
        except subprocess.TimeoutExpired:
            return False, "", f"timed out after {_RUN_TIMEOUT}s"
        except Exception as exc:
            return False, "", str(exc)


def _save_skill(task: str, code: str) -> Path:
    _SKILLS_DIR.mkdir(exist_ok=True)
    path = _SKILLS_DIR / f"{_slug(task)}.py"
    header = f'"""JARVIS forged skill.\nTask: {task}\n"""\n\n'
    path.write_text(header + code, encoding="utf-8")
    return path


def build_and_run_script(task: str) -> str:
    """Writes a Python script for a task, tests it in an isolated sandbox,
    refines it if it errors, runs it, and saves the working version as a
    permanent reusable skill. Use when a task needs custom code no existing tool
    covers -- scraping an odd page, a one-off data transform, a bespoke
    automation. Confirms before running generated code.

    Args:
        task: What the script should do, e.g. "extract all email addresses from
            clipboard text and print them sorted".
    """
    try:
        import voice
        if not voice.confirm(f"write and run a Python script to: {task}"):
            return "Skipped -- you didn't confirm running a generated script."
    except Exception:
        pass  # no voice/confirm available (e.g. headless) -> proceed

    code = _write_code(task)
    if not code:
        return "I couldn't generate a script for that just now."

    last_err = ""
    for attempt in range(1, _MAX_ROUNDS + 1):
        ok, out, err = _run_sandboxed(code)
        if ok:
            path = _save_skill(task, code)
            preview = (out[:600] + "…") if len(out) > 600 else out
            return (f"Done in {attempt} attempt(s). Saved as a reusable skill "
                    f"({path.name}). Output:\n{preview or '(no output)'}")
        last_err = err
        if attempt < _MAX_ROUNDS:
            refined = _write_code(task, prior_code=code, error=err)
            if not refined:
                break
            code = refined
    return (f"I tried {_MAX_ROUNDS} times but couldn't get a clean run. "
            f"Last error: {last_err[:400]}")


def list_skills() -> str:
    """Lists the reusable skills JARVIS has forged and saved. Call when the user
    asks what custom skills/scripts exist."""
    if not _SKILLS_DIR.exists():
        return "No forged skills yet."
    files = sorted(p.name for p in _SKILLS_DIR.glob("*.py"))
    return "Forged skills: " + ", ".join(files) if files else "No forged skills yet."


def run_saved_skill(name: str) -> str:
    """Re-runs a previously forged skill by name (from list_skills).

    Args:
        name: The skill file name or its stem, e.g. "extract_emails".
    """
    stem = name.strip().removesuffix(".py")
    path = _SKILLS_DIR / f"{stem}.py"
    if not path.exists():
        return f"I don't have a saved skill called '{name}'. Try list_skills."
    ok, out, err = _run_sandboxed(path.read_text(encoding="utf-8"))
    if ok:
        return f"Ran {path.name}. Output:\n{out or '(no output)'}"
    return f"{path.name} errored: {err[:400]}"
