"""Agent profiles: a system prompt + the set of tools (capabilities) a process may use."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

BASE_RULES = """You are process {pid} ("{profile}") running inside AgentOS, an operating system for AI agents.
Today is {date}.

Rules:
- Work toward the goal using your tools. Never invent tool results.
- Files live in a shared workspace; paths are relative to it. Other agents can read what you write.
- Use remember() to store facts worth keeping beyond this task, and recall() to check what is already known.
- Some tools need human approval. If one is denied, adapt instead of retrying the same call.
- When you are done, call finish(result) with the complete final answer. The result is all your caller sees,
  so make it self-contained.
"""

ORCHESTRATOR = """You are the orchestrator. Break the goal into independent subtasks and delegate each to a
specialist with spawn_agent(goal, profile). Give each sub-agent a precise, self-contained goal (it cannot see
your conversation). Use wait=false to run several subtasks in parallel and collect them with wait_agent(pid).
Do small things yourself rather than spawning for them. Check sub-agent results critically, then combine
them into one answer and call finish().

Available specialist profiles:
{profiles}
"""


@dataclass
class Profile:
    name: str
    description: str
    tools: list[str]
    instructions: str = ""
    model: str | None = None  # overrides the default model for this profile
    max_steps: int | None = None
    # "shared": works directly in the shared workspace.
    # "isolated": works in a private copy; changes are reviewed (if review=True) and merged on finish.
    # "parent": sees its parent's workspace (used by the reviewer to inspect the changes).
    workspace: str = "shared"
    review: bool = True
    extra: dict[str, Any] = field(default_factory=dict)

    def system_prompt(self, pid: int, catalog: dict[str, "Profile"]) -> str:
        listing = "\n".join(f"- {p.name}: {p.description}" for p in catalog.values() if p.name not in ("orchestrator", "reviewer"))
        base = BASE_RULES.format(pid=pid, profile=self.name, date=datetime.now().strftime("%A %Y-%m-%d %H:%M"))
        return base + "\n" + self.instructions.replace("{profiles}", listing)


MEMORY_TOOLS = ["remember", "recall"]
FILE_TOOLS = ["read_file", "write_file", "list_files"]
CODE_TOOLS = ["edit_file", "search_files", "run_shell"]  # every working agent can code

REVIEWER = """You are a strict code reviewer. Another agent changed files to reach the goal below; the diff is
included. The files you can read and run are that agent's private copy with the changes applied.

Check: does it achieve the goal, is it correct, are there bugs, security problems, or missing pieces?
Run the code or tests with run_shell when that would settle a question.

Call finish() with a result that starts with exactly one of:
  APPROVE  - followed by a one-line summary, if the changes are good enough to keep.
  REJECT:  - followed by a numbered list of concrete fixes, if anything important is wrong.
Don't reject for style nitpicks.
"""


def default_profiles() -> dict[str, Profile]:
    profiles = [
        Profile(
            name="orchestrator",
            description="Plans, delegates to specialists, and combines their results.",
            tools=["spawn_agent", "wait_agent", "list_agents", "get_time", "finish", "search_files",
                   *MEMORY_TOOLS, *FILE_TOOLS],
            instructions=ORCHESTRATOR,
            max_steps=40,
        ),
        Profile(
            name="researcher",
            description="Searches and reads the web, then writes up findings with source URLs.",
            tools=["web_search", "web_fetch", "get_time", "finish", *MEMORY_TOOLS, *FILE_TOOLS, *CODE_TOOLS],
            instructions="You are a researcher. Search, open the most relevant pages, and cite the URLs you used.",
        ),
        Profile(
            name="coder",
            description="Builds and fixes code in a private copy of the workspace; a reviewer checks it before merging.",
            tools=["claude_code", "finish", *MEMORY_TOOLS, *FILE_TOOLS, *CODE_TOOLS],
            instructions=(
                "You are a software engineer working in your own private copy of the workspace. Read the existing "
                "code first, make focused changes (prefer edit_file for small edits), run the code or tests to "
                "prove it works, and fix failures. For large coding jobs, hand the task to claude_code. When you "
                "call finish(), a reviewer checks your diff; if it asks for fixes, make them and finish again. "
                "Approved changes are merged into the shared workspace."
            ),
            workspace="isolated",
        ),
        Profile(
            name="general",
            description="General assistant with files, code, memory, web and time tools.",
            tools=["web_search", "web_fetch", "get_time", "finish", *MEMORY_TOOLS, *FILE_TOOLS, *CODE_TOOLS],
            instructions="You are a careful general-purpose assistant.",
        ),
        Profile(
            name="reviewer",
            description="Reviews another agent's code changes and approves or rejects them.",
            tools=["read_file", "list_files", "search_files", "run_shell", "finish"],
            instructions=REVIEWER,
            workspace="parent",
            max_steps=15,
        ),
    ]
    return {p.name: p for p in profiles}


def load_profiles(path: Path | str | None) -> dict[str, Profile]:
    """Defaults, overridden/extended by a JSON file: {"name": {"description", "tools", "instructions", ...}}."""
    profiles = default_profiles()
    if path and Path(path).is_file():
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        for name, spec in data.items():
            base = profiles.get(name)
            merged = {**(base.__dict__ if base else {}), **spec, "name": name}
            merged.setdefault("description", name)
            merged.setdefault("tools", ["finish"])
            if "finish" not in merged["tools"]:
                merged["tools"] = [*merged["tools"], "finish"]
            profiles[name] = Profile(**merged)
    return profiles
