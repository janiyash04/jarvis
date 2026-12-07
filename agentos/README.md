# AgentOS

An operating-system layer for AI agents. It runs on top of Windows, macOS or Linux and does for agents
what an OS does for programs.

| OS concept        | AgentOS                                                                 |
|-------------------|-------------------------------------------------------------------------|
| Processes         | Each agent is a process with a PID, parent, state, priority and transcript |
| Scheduler / CPU   | Priority queue, max concurrent agents, per-model rate limiting (free-tier safe) |
| Blocking I/O      | An agent waiting on a child or an approval gives up its slot, so parents never starve children |
| System calls      | Tools, validated against a JSON schema, with output limits and timeouts |
| Permissions       | Profiles decide which tools a process may call; risky tools need human approval |
| Memory            | Long-term memory shared by all agents (SQLite full-text search) plus context trimming |
| File system       | A shared workspace; agents cannot read or write outside it |
| Sandbox           | Shell commands run with a timeout, a process-tree kill and no secrets in the env (optional Docker, no network) |
| Private workspaces | Coding agents work on their own copy, like a git branch, and changes merge back only if nobody else touched those files |
| Code review       | A reviewer agent checks every diff, runs tests and approves it or sends it back with fixes |
| Interrupts / cron | Timers that start agents on a schedule |
| Crash recovery    | Every step is checkpointed; after a restart, unfinished agents resume where they stopped |
| Logs              | Full audit log of spawns, tool calls, approvals, model calls and token use |
| Shell / GUI       | CLI, HTTP API, live event stream and a web dashboard |

Everything runs free: Gemini's free tier, or local models with Ollama. Storage is one SQLite file.

## Install

```bash
cd agentos
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
```

Get a free Gemini key at https://aistudio.google.com/apikey, then:

```bash
# Windows PowerShell:  $env:GEMINI_API_KEY="..."
export GEMINI_API_KEY=...
```

## Use it

```bash
agentos serve                        # dashboard at http://127.0.0.1:8765
agentos run "Find 3 free vector databases and compare them in notes/vectordb.md"
agentos run "Write and test a Python script that renames photos by date" -p coder
agentos ps                           # process table
agentos show 3 --full                # one process with its transcript
agentos logs --pid 3                 # audit log
agentos kill 3                       # kills 3 and all its children
agentos diff 5                       # pending changes of a coding agent
agentos clean                        # delete leftover private workspaces
agentos memory "vector"              # search long-term memory
agentos timer add --name news --goal "Summarize today's AI news into notes/news.md" --every 86400
```

`agentos run` asks for approvals in the terminal. With `agentos serve`, approvals appear in the dashboard
and agents wait for you.

## Built-in profiles

- **orchestrator**: plans, spawns specialists (in parallel if useful), checks and combines their results.
- **researcher**: web search and fetch, writes findings with sources, and can write and run code.
- **coder**: works in a **private workspace**; can hand big jobs to Claude Code (`claude` CLI). Every finish is reviewed before merging.
- **general**: files, code, memory, web and time.
- **reviewer**: used automatically; reads the coder's private copy, can run tests, and replies `APPROVE` or `REJECT: fixes`.

## Every agent can code, safely

Every working agent has `edit_file`, `search_files` and `run_shell`. Three layers keep that safe:

1. **Sandbox.** Set `AGENTOS_DOCKER_IMAGE=python:3.12-slim` (needs Docker Desktop). Shell commands then run in a
   throwaway container with no network, 1 GB RAM and 1 CPU, and see only that agent's folder. Because nothing can
   escape, `run_shell` no longer asks for approval (`AGENTOS_TRUST_DOCKER=0` turns approvals back on). If Docker
   isn't running, commands fail rather than run on your PC. Without Docker, `run_shell` always asks you first.
2. **Private workspaces.** A coder gets a copy of the shared workspace. Nothing it does touches the shared files
   until it finishes. Then only the files it changed are merged, and only if no other agent changed the same file in
   the meantime. Clashes are reported as conflicts and its version is kept for you. Two coders can work in parallel
   without overwriting each other.
3. **Review.** When a coder calls `finish()`, a reviewer agent gets the diff, can read and run the code, and either
   approves (changes merge) or rejects with a list of fixes (the coder keeps working). After
   `AGENTOS_REVIEW_ROUNDS` rejections (default 3), nothing is merged and the work stays in its private folder.

Watch it live in the dashboard: an isolated agent's detail view shows its pending diff. From the terminal, use
`agentos diff <pid>`. `agentos clean` deletes leftover private folders of finished agents.

Any profile in `profiles.json` can use this with `"workspace": "isolated"` (and `"review": false` to skip review).

Add or change profiles in `~/.agentos/profiles.json` (see `examples/profiles.example.json`). Each profile can use
a different model, for example a local coder model through Ollama.

## Models

Set `AGENTOS_MODEL` to `provider/model`:

- `gemini/gemini-2.5-flash` (default; free tier)
- `ollama/llama3.1`, `ollama/qwen2.5-coder` (local and free; run `ollama serve`)
- `groq/<model>` (`GROQ_API_KEY`), `openrouter/<model>` (`OPENROUTER_API_KEY`), `openai/<model>`
- `echo` (offline test model that finishes at once)

If Google renames the free model, just change `AGENTOS_MODEL`.

## Configuration (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `AGENTOS_HOME` | `~/.agentos` | database, workspace, profiles.json |
| `AGENTOS_MODEL` | `gemini/gemini-2.5-flash` | default model |
| `AGENTOS_MAX_CONCURRENT` | 3 | agents thinking at the same time |
| `AGENTOS_RPM` | 10 | model requests per minute (keep under your free quota) |
| `AGENTOS_MAX_STEPS` | 25 | steps per agent before it is stopped |
| `AGENTOS_MAX_DEPTH` | 3 | how deep agents can spawn sub-agents |
| `AGENTOS_MAX_PROCESSES` | 50 | active process limit |
| `AGENTOS_AUTO_APPROVE` | (none) | comma list of tools that skip approval, or `all` |
| `AGENTOS_TOKEN` | (none) | API bearer token; required to listen beyond 127.0.0.1 |
| `AGENTOS_DOCKER_IMAGE` | (none) | e.g. `python:3.12-slim`; shell commands then run in Docker with no network |
| `AGENTOS_TRUST_DOCKER` | 1 | with Docker on, run shell commands without asking |
| `AGENTOS_REVIEW_ROUNDS` | 3 | reviewer rejections before giving up on merging |

## Plug JARVIS in

See `examples/jarvis_integration.py`. Either embed the kernel and register JARVIS's functions as tools
(`@kernel.tools.tool()`), or keep JARVIS separate and call `POST /api/run`.

## HTTP API

| Method | Path | |
|---|---|---|
| POST | `/api/processes` | spawn `{goal, profile, priority}` → `{pid}` |
| POST | `/api/run` | spawn and wait, returns the finished process |
| GET | `/api/processes`, `/api/processes/{pid}` | list / detail with transcript |
| GET | `/api/processes/{pid}/diff` | pending changes of an isolated agent |
| POST | `/api/sandboxes/clean` | delete private workspaces of finished agents |
| POST | `/api/processes/{pid}/kill` | kill with children |
| GET/POST | `/api/approvals`, `/api/approvals/{id}` | pending approvals / `{approve: true}` |
| GET | `/api/logs`, `/api/events` | audit log / live server-sent events |
| GET/POST/DELETE | `/api/memory` | search, add, forget |
| GET/POST/DELETE | `/api/timers` | scheduled agents |
| GET | `/api/files`, `/api/files/read` | browse the workspace |
| GET | `/api/stats`, `/api/profiles`, `/api/tools` | system info |

## Tests

```bash
pytest
```

The tests use scripted models, so they need no API key or network.

## Layout

```
agentos/
  kernel.py        process table, syscalls, permissions, approvals, timers, audit
  agent.py         think → act loop, retries, checkpointing, crash repair
  scheduler.py     priority scheduler, slots, rate limiter
  memory.py        long-term memory + context trimming
  sandbox.py       workspace jail + command runner
  changeset.py     private workspaces: copy, diff, conflict-safe merge
  tools.py         tool registry and schemas
  builtin_tools.py the system calls agents can use
  profiles.py      agent roles and permissions
  models/          gemini, openai-compatible (ollama/groq/openrouter), scripted
  api.py           FastAPI server;  dashboard.html  web UI;  cli.py  command line
```
