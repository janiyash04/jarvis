# What's where in the Jarvis folder

## Things you double-click

| Where | What |
|---|---|
| **`Jarvis` shortcut** (Desktop, Start menu, or pin it to the taskbar) | The one to use. Jarvis also starts by itself when you log in. Right-click the orb by the clock for Talk, Dashboard, Game mode, Restart, Quit. |
| `start_jarvis.vbs` | Starts Jarvis under `jarvis_watchdog.py`, which restarts it if it ever crashes. |
| `launchers\` | Everything else you might click (listed below). |
| `evals\*.cmd` | Test and speed checks (`RUN_QUICK`, `LATENCY`, `RELIABILITY`, `OPEN_APPS_CHECK`...). Results land in `evals\results\`. |

`launchers\`:
- `START_JARVIS`: start Jarvis (closes old copies first).
- `RESTART_JARVIS`: restart it.
- `UPDATE_JARVIS`: install missing packages, run tests, restart.
- `RUN_JARVIS_TESTS` / `RUN_JARVIS_TESTS_QUICK`: full / quick behaviour tests.
- `FULL_CHECK`: system check plus all tests.
- `INSTALL_CLAUDE_CODE`: one-time setup so Claude Code can write and fix Jarvis's app skills.
- `CHECK_KEYS`: are the API keys working?
- `RECONNECT_GOOGLE`: fix Calendar/Gmail sign-in.
- `DEPLOY_RELAY`: copy the Telegram relay code and open Cloudflare.
- `ENABLE_WAKE_ON_LAN`: one-time Windows setup for `/wake`.

## Your settings and data (don't share these)

| File | What |
|---|---|
| `.env` | API keys and settings. |
| `credentials.json`, `token.json` | Google sign-in. |
| `jarvis_memory.db` | Memory and conversation history. |
| `jarvis_tasks.db`, `jarvis_automation.db` | Reminders, tasks, taught routines. |
| `profile\about_me.md` | What Jarvis knows about you. Edit freely. |
| `jarvis.log` | What Jarvis did and why. Look here when something goes wrong. |
| `logs\` | `watchdog.log` (restarts), `crash.log` (native crash dumps), check-script output. |

## Reading material

- `README.md` explains what Jarvis is.
- `docs\` holds the setup guide, roadmap, project notes and research.

## The code (you don't need to touch this)

| Folder | What it does |
|---|---|
| `agent\` | The brain's rules: which tools exist, permission checks, the "never claim what didn't happen" guard. |
| `prompts\` | Jarvis's personality and instructions (plain text). |
| `desktop\` | Opening apps, windows, clipboard, keyboard and mouse. |
| `browser\` | Opening websites. |
| `vision\`, `ui_system\` | Seeing the screen. |
| `memory_system\` | Long-term memory. |
| `security\`, `verification\`, `planner\`, `core\` | Safety checks, checking actions worked, multi-step plans, shared types. |
| `automation\`, `skills\`, `plugins\` | Taught routines and add-on skills. |
| `providers\` | The local model (Ollama). |
| `relay\` | Telegram cloud relay (runs on Cloudflare). |
| `claude_plugins\jarvis-dev-team\` | Claude Code's helpers for Jarvis's coding jobs: planner, tester, code reviewer, security reviewer (from Everything Claude Code). |
| `handoffs\` | Coding tasks sent to Claude Code, and its review reports (`handoffs\reviews\`). |
| `release\`, `scripts\`, `diagnostics\`, `performance\` | Packaging, helper scripts, self-checks. |
| `tests\`, `evals\` | Automatic tests. |
| `shell.html`, `ui.py`, `ui_companion.py` | The orb, panel and dashboard window. |
| `assets\` | The orb icons (taskbar, tray, shortcuts). |
| `game_mode.py` | Frees memory and pauses background work while you play. |
| `voices\`, `ffmpeg.exe`, `hand_landmarker.task` | Voice model, audio tool, hand-gesture model. |
| `venv\`, `__pycache__\` | Python's own files. Never edit. |
| `_to_delete\` | Old files I moved out of the way. Safe to delete. |

The `.py` files in the main folder are Jarvis's main parts. They have to stay
there because they load each other by name.
- **Core:** `main.py` (start), `gemini_client.py` (the brain), `router.py`
  (instant answers), `fast_lane.py` (quick Groq answers), `free_brain.py`
  (backup AIs), `voice.py` / `stt_*.py` (listening and speaking),
  `telegram_channel.py` (phone).
- **Tools:** `actions.py`, `google_services.py`, `computer_use.py`,
  `power_settings.py`, `reminders.py`, `news.py`, `stocks.py` and similar.

## Only ONE real Jarvis

The real Jarvis is **C:\dev\jarvis**. The Desktop folders `jarvis OLD - don't use`,
`jarvis-v2`, `jarvis-v3` and `Chatgpt_jarvis` are old copies. Don't start them.

## If something goes wrong
1. `jarvis.log`: what Jarvis did and why.
2. `logs\watchdog.log`: whether it crashed and was restarted.
3. `logs\crash.log`: low-level crash dumps (only written when Python itself dies).
4. `requirements.lock`: the exact package versions that last passed all tests.

## New parts (2026-11-07)
- `specialists.py`: Jarvis hands heavy text jobs (research, writing, reviews) to free specialist AIs.
- `claude_worker.py` + `app_skills.py`: Claude Code learns apps and repairs broken skills; skills live in `skills\apps\`.
- `sleep_mode.py`: nightly review, 1-6 am when idle. Reports go to `logs\sleep-<date>.md`.
- `browser_shortcuts.py`: open sites straight to search results.
- Screen control now plans most steps from Windows' list of on-screen buttons with a fast text model (Groq), and only uses screenshots when it has to.

## New parts (2026-11-23)
- `agentos\`: an "operating system" for AI agents -- background agent teams that plan, split work, code in private copies with a reviewer, and survive restarts. See `agentos\README.md`.
- `agent_os_bridge.py`: connects it to Jarvis (free model ladder, safe read-only tools, Claude Code, approvals, emergency stop). Say "start agents on ...", "agent status", "approve agent request 3", "stop the agents".
- `agentos_data\`: the agents' database and workspace (your data -- not in git).
- Dashboard for the agents: http://127.0.0.1:8765 while Jarvis runs.

## The Jarvis window (2026-11-07)
- **Orb** (bottom-right): Jarvis when idle. Click it to open the chat panel; drag it anywhere (it remembers).
- **Caption pill**: while you talk to it, the orb grows into a one-line caption; it folds back a few seconds after.
- **Panel**: chat, research/email/calendar cards, typing, suggestion chips, mic button. Esc or X closes it, the pin keeps it open, the arrows open the full dashboard.
- **Full dashboard**: on request ("show the dashboard") or when a map/website/camera needs room. CLOSE in the dock (or Esc) goes back to the orb.
- Hidden automatically while a game, full-screen video or presentation is in front.
- Code: `ui_system/companion.css`, `ui_system/companion.js` (page), `ui_companion.py` (window sizing/Win32), `ui.py` (layout rules).

## Stock research (added 2026-11-23)

| Where | What |
|---|---|
| `trader\` | Claude-powered stock scanner: watches the watchlist in market hours, asks Claude, texts alerts to Telegram. Never trades. |
| `trading_tools.py` | The four JARVIS tools for it (`trading.scan`, `trading.analyze`, `trading.alerts`, `trading.performance`). |
| `trader_journal.db` | Every alert and how it turned out. |
| `trader_sheet.json`, `trader_sheets_token.json` | The "JARVIS Trade Journal" Google Sheet link and its own sign-in (only files JARVIS creates). Don't share the token. |
| `launchers\CONNECT_TRADE_SHEET` | One-time sheet sign-in. |
| `.env` | Trader settings: `ALPACA_*` keys, `WATCHLIST`, `CLAUDE_MODEL`, `SCAN_INTERVAL_MIN`, `MAX_ANALYSES_PER_SCAN`, `ALERT_MIN_CONFIDENCE`, `PAPER_ACCOUNT`. |
| `handoffs\installers\`, `handoffs\diagnostics_*\` | Install bundles and one-off test/memory reports. Safe to delete. |
