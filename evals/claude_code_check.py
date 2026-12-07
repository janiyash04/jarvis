"""End-to-end check that Jarvis can hand a coding job to Claude Code (2026-11-14).
Makes a tiny sandbox project, asks Claude Code to add a function + test, checks the result."""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import claude_worker as cw  # noqa: E402

box = ROOT / "evals" / "results" / "claude_sandbox"
box.mkdir(parents=True, exist_ok=True)
(box / "mathutil.py").write_text('def add(a, b):\n    return a + b\n', encoding="utf-8")
for f in ("test_mathutil.py",):
    (box / f).unlink(missing_ok=True)
said = []
cw._announce = lambda t: (said.append(t), print(t))
t0 = time.time()
print("Claude Code:", cw.executable() or "not installed")
print("sign-in:", cw.check_login())
cw._coding_job("In mathutil.py add a function multiply(a, b) that returns a*b. Then create test_mathutil.py with "
               "plain asserts for add and multiply (no pytest needed) that runs when executed with python, and run it.",
               box)
code = (box / "mathutil.py").read_text(encoding="utf-8")
coding_said = said[-1] if said else "(none)"
# the dev team: a read-only review of the sandbox with code-reviewer + security-reviewer
cw._review_job(box, "mathutil.py and its test")
review_said = said[-1] if said else "(none)"
team_used = "Review:" in coding_said or "Review:" in review_said
ok = "def multiply" in code and (box / "test_mathutil.py").exists() and "review" in review_said.lower()
report = (f"# Claude Code check\n\nResult: {'PASS' if ok else 'FAIL'} in {time.time() - t0:.0f}s\n\n"
          f"Coding job: {coding_said}\n\nReview job: {review_said}\n\nDev team verdict line seen: {team_used}\n\n"
          f"mathutil.py:\n```\n{code}\n```\n")
(ROOT / "evals" / "results" / "claude_code.md").write_text(report, encoding="utf-8")
print(report)
