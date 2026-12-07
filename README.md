# JARVIS: a voice-first AI agent for Windows

JARVIS is a personal AI agent that runs on my PC. Say "Hey Jarvis" and it plans and carries out real tasks: opening apps and sites, controlling the desktop, reading the screen, managing Google Calendar and Gmail, researching, and handing coding work to Claude Code. Every action that changes something waits for spoken confirmation, and a truthfulness guard stops it from claiming an action it didn't verify.

## Highlights
- **Multi-model orchestration:** Gemini plans and routes tasks to tools and specialist models, with free fallback models and a Claude Code hand-off for coding.
- **Tool use with safety rails:** a permission layer, spoken confirmation before any change, and deletes that go to the Recycle Bin or Trash.
- **Grounded actions:** observes the screen before and after acting (OCR, UI Automation targets) instead of assuming it worked.
- **Memory:** long-term and semantic memory in SQLite, plus a user profile it loads every turn.
- **Voice:** wake word (openWakeWord), local speech-to-text (faster-whisper), neural TTS (Piper, Edge TTS).
- **Extras:** hand-gesture and camera control (MediaPipe), Telegram remote control, a stock-research plugin.
- **Tested:** 800+ automated tests plus eval suites for latency, reliability and app launching.

## Tech stack
Python, Google Gemini API, Claude Code, FastAPI, SQLite, MediaPipe, OpenCV, faster-whisper, Piper TTS, pywebview, Windows UI Automation.

## Code map
| Folder | What it does |
|---|---|
| `agent/` | Tool catalog, permission checks, truthfulness guard |
| `planner/` | Intent detection and routing |
| `prompts/` | Personality and tool-use policy |
| `desktop/`, `browser/` | Apps, windows, keyboard, mouse, websites |
| `vision/`, `ui_system/` | Seeing and reading the screen |
| `memory_system/` | Long-term memory |
| `trader/` | Stock research and alerts plugin |
| `tests/`, `evals/` | Test suite and evals |

Secrets (`.env`, Google tokens), databases and logs are git-ignored. Copy `.env.example` to `.env` and add your own keys.

---

## Full guide

A personal, always-on voice assistant for your Windows PC, powered by Google
Gemini. It restores your saved safe dashboard mode (minimized by default) and
keeps wake-word detection active.
Say "Hey Jarvis" to begin a voice session without opening the dashboard; it keeps
taking commands until you say "go back to sleep". It can open apps, websites, run terminal
commands, read/write files, check assignments due, and check your Google
Calendar or Gmail, all running locally with the code fully visible to you.

The dashboard's look (dark tech palette, monospace HUD typography, glow +
radar-scan effects) is generated from the "HUD / Sci-Fi FUI" design system in
[ui-ux-pro-max](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill), a
design-intelligence tool built for exactly this kind of AI/voice-assistant
interface.

## What it can do

- Answer questions (general chat, powered by Gemini)
- Open applications, files, or folders ("open notepad", "open chrome")
- Open websites ("open youtube.com")
- Run terminal commands (asks you to say "yes" to confirm first)
- Read and write files (asks you to say "yes" to confirm before writing)
- Tell you the current date and time
- Show what's due in your "Claude assignments" folder
- Check your Google Calendar, and create, edit, or delete events
- Check your Gmail, search it ("find emails from timo"), draft + send new
  emails, and delete matching emails (moves to Trash, recoverable for 30
  days — never permanent)
- Show a full-screen HUD dashboard only when explicitly requested: glowing status
  orb with a radar-scan sweep while thinking, your assignments on the left,
  calendar/email results on the right — and hide itself immediately the
  moment you ask it to actually do something on-screen (open an app or
  website), so it never blocks your view; run quietly in the background
  otherwise (tray icon near the clock)

Anything that changes something — running a command, writing a file,
creating/editing/deleting a calendar event, sending an email, or deleting an
email — always pauses, speaks what it's about to do, and waits for you to say
"yes" out loud before it goes ahead. For emails specifically: composing
drafts the email in Gmail first, asks you to confirm, and only sends if you
say yes — if you don't, the draft is left in Gmail for you to review or send
yourself. Deleting finds the matching email, confirms with you, then moves it
to Trash (not permanently deleted — Gmail keeps it there for 30 days). (If no
microphone is available, everything falls back to typing in the console.)

## How the conversation works

Say **"Hey Jarvis"** → it says "Yes?" while remaining minimized → give it a
command → it acts on it and stays listening for your next one, no need to
say "Hey Jarvis" again → keep going as long as you want → say **"go back to
sleep"** when you're done, and it goes back to only listening for the wake
word. Say **"quit"** or **"exit"** any time to shut Jarvis down completely.

Say **"show the dashboard"** to restore it. Say **"hide the dashboard"**,
**"close the dashboard"**, or **"minimize the dashboard"** to return it to the
taskbar without stopping voice, memory, vision, camera, or tools.

## Setup (Windows)

1. **Install Python 3.10+** if you don't have it: https://python.org/downloads

2. **Get a free Gemini API key**: go to https://aistudio.google.com/apikey,
   sign in with your Google account, and click "Create API key". Copy it.

3. **Open a terminal in this `jarvis` folder** (Shift + Right-click inside the
   folder in File Explorer → "Open PowerShell window here", or `cd` to it in
   Command Prompt).

4. **Create a virtual environment and activate it:**
   ```
   python -m venv venv
   venv\Scripts\activate
   ```

5. **Install the dependencies:**
   ```
   pip install -r requirements.txt
   ```
   If `pyaudio` fails to install (common on Windows), run:
   ```
   pip install pipwin
   pipwin install pyaudio
   ```

6. **Add your API key:** open `.env` in this folder and replace
   `paste_your_key_here` with your real Gemini key, then save.

7. **Test that you can actually hear it:**
   ```
   python test_voice.py
   ```
   If you hear nothing, check Windows' Volume Mixer and default playback
   device before moving on.

8. **(Optional) Set up Calendar + Gmail access** — see the section below.
   Skip this if you just want the assistant working first; those tools will
   simply give an error message until you do this.

9. **Run it:**
   ```
   python main.py
   ```
   Once confirmed working, switch to running with no console window at all:
   ```
   pythonw main.py
   ```

10. Say **"Hey Jarvis"** — Jarvis answers while the dashboard stays minimized.
    Say **"show the dashboard"** only when you want it restored. Say **"go back
    to sleep"** to end the session, or **"quit"**/**"exit"** to shut it down.
    A tray icon (small "J" near your clock) also lets you quit it from there.

## Setting up Calendar + Gmail access

This is separate from your Gemini key — it's a Google OAuth credential that
only you can create, since it involves your own Google Cloud account. It
takes about 5 minutes, once:

1. Go to https://console.cloud.google.com/ and select (or create) a project
   — you can reuse the same project your Gemini key is in.
2. Go to **APIs & Services → Library**, search for and enable:
   - **Google Calendar API**
   - **Gmail API**
3. Go to **APIs & Services → OAuth consent screen**. Choose **External**,
   fill in the required fields (app name, your email), and add your own
   Google account under **Test users**. You don't need to publish it.
4. Go to **APIs & Services → Credentials → Create Credentials → OAuth client
   ID**. Choose **Desktop app** as the application type, name it anything,
   and click Create.
5. Download the JSON file it gives you, rename it to `credentials.json`, and
   place it directly in this `jarvis` folder.
6. The first time you ask Jarvis about your calendar or email, a browser tab
   will open asking you to sign in and approve access. You'll likely see a
   "Google hasn't verified this app" warning — that's expected for a personal
   project like this one; click **Advanced → Go to (your app name)** to
   continue. On the permissions screen, approve Calendar and Gmail access
   (read, compose/send drafts, and modify — the last one is needed so
   deleting an email can move it to Trash). After you approve once, a
   `token.json` is cached in this folder so it won't ask again.

   If you already set this up before edit/send or search/delete were added
   and something seems stuck on an old permission set, just delete
   `token.json` from this folder and it'll prompt you to re-approve
   automatically (you'll see the new Gmail permission on that next consent
   screen).

## Running it without a terminal / always-on

`start_jarvis.vbs` in this folder launches Jarvis completely silently — no
console window, no PowerShell — using `pythonw.exe` from the venv. Double-click
it any time to start Jarvis by hand.

A shortcut to it has also been placed in your Windows Startup folder
(`shell:startup`), so Jarvis now starts automatically, silently, every time you
log into Windows — you'll just see the tray icon appear. To stop it from
auto-starting, delete the "start_jarvis - Shortcut" file from that Startup
folder. To stop Jarvis itself once it's running, right-click the tray icon and
choose "Quit Jarvis".

## Assignments due

Jarvis reads your "Claude assignments" folder (the one next to this `jarvis`
folder on your Desktop) two ways:

- **Simple:** it just lists your assignment subfolders, most recent first.
- **With real due dates:** add a file named `due_dates.txt` directly inside
  the "Claude assignments" folder, one line each:
  ```
  Unit 5 Assignment: 2026-07-10
  Unit 6 Assignment: 2026-07-14
  ```
  Jarvis will parse, sort, and flag anything overdue or due soon.

If your assignments folder lives somewhere else, set an `ASSIGNMENTS_FOLDER`
environment variable (or add it to `.env`) pointing at the right path.

## Troubleshooting

- **No sound at all:** run `python test_voice.py` on its own first — if
  that's silent too, it's a Windows/audio config issue (check the Volume
  Mixer and default playback device), not something in Jarvis's code.
- **No microphone / speech not recognized:** falls back to typed input in
  the console (only works when running `python main.py`, not `pythonw`).
- **`ModuleNotFoundError`:** run `pip install <missing_module_name>` for
  whatever it names.
- **Wrong voice/too fast:** adjust the `engine.setProperty("rate", 175)`
  line in `voice.py`.
- **"API key not valid":** double check `.env` actually has your real Gemini
  key (not the placeholder text), no stray quotes or spaces.
- **Calendar/Gmail errors:** make sure `credentials.json` is in this folder
  and you completed the one-time browser sign-in (see above).
- **Dashboard font looks like a plain default font:** it's designed for
  "Share Tech Mono" (a free Google Font) but falls back to Consolas
  automatically if that's not installed. For the authentic HUD look,
  download and install "Share Tech Mono" from
  https://fonts.google.com/specimen/Share+Tech+Mono, then restart Jarvis.

## Extending it

New capabilities should be registered through `tools.ToolRegistry` with typed
metadata, a permission level, timeout, owner, and verification strategy. The
current legacy implementations remain usable while they are migrated; the
roadmap's priority tools already use structured adapters. Do not bypass the
registry's permission boundary or a tool's confirmation and verification.
Screen and camera features should go through `vision.VisionManager`; only its
Camera Manager may own a physical webcam connection.
Desktop actions should go through `desktop.DesktopManager`. Text entry requires
an exact verified native-window handle; destructive file and power operations
must keep their scoped confirmation boundary.
Browser navigation and page reading should go through `browser.BrowserManager`;
callers must distinguish a requested handoff from a verified tab, URL, and
window location.

## Files

- `main.py` — the session loop (wake word → active session → stop), plus
  the tray icon and dashboard
- `core/` — shared runtime IDs, state enums, structured results, and the
  thread-safe State Manager
- `tools/` — typed Tool Registry, metadata, permission classifications,
  execution history, and structured adapters for priority tools
- `security/` — scoped confirmations, permissions, secret redaction, audit,
  emergency stop, stale-action checks, and provider privacy policy
- `planner/` — deterministic intent routing; clear local commands bypass Gemini
- `verification/` — reusable process, URL, UI, camera, file, clipboard, focus,
  and optional visual verification strategies
- `providers/` — provider-neutral AI requests/responses, capability registry,
  privacy-aware router, Gemini adapter, and deterministic mock provider
- `prompts/` — focused policy layers composed per request
- `voice.py` — microphone input (speech-to-text) and spoken replies
  (text-to-speech)
- `voice_manager.py` — centralized microphone/audio queue ownership,
  cancellation, barge-in handling, state updates, and latency tracing
- `vision/` — typed screen/camera frames, capture-safe dashboard exclusion,
  active-window and region capture, coordinate transforms, deterministic mocks,
  and shared single-owner camera subscriptions
- `desktop/` — application/window resolution, focus-verified input, cancellable
  mouse actions, clipboard, atomic files and safe deletion, browser handoff,
  media/power controls, and deterministic desktop mocks
- `browser/` — browser/embed selection, verified navigation and focus, tab and
  download state, bounded untrusted page reading, automation adapters, and mocks
- `memory_system/` — additive SQLite migrations, restart-safe turns and session
  summaries, preferences, active projects, procedures, corrections, candidates,
  secret filtering, keyword search, and exact-ID deletion
- `plugins/` — local manifest validation, permission-scoped lifecycle, dynamic
  Tool Registry/event/widget registration, isolated settings/storage, health,
  persisted enable state, and a safe example plugin
- `automation/` — inspectable taught routines, verified action recording,
  editable/reapproved steps, declarative conditions and triggers, safe playback,
  cancellation, run history, and suggestion-only habit detection
- `ui_system/` — validated visual settings, multi-monitor/orb placement, widget
  lifecycle state, bounded diagnostics/memory/plugin/settings panels, and mocks
- `ui_tools.py` — voice-safe inspection and updates for UI-only preferences
- `performance/` — bounded latency/resource traces, budgets, lazy instrumentation,
  measured caching, and reproducible before/after benchmark documentation
- `diagnostics/` — timeout-isolated subsystem health, repeated failures, tool
  success rates, read-only database integrity, explanations, and redacted exports
- `gemini_client.py` — connects Gemini to all the tools below
- `actions.py` — open apps, run commands, read/write files, etc.
- `assignments.py` — reads the "Claude assignments" folder
- `google_services.py` — Google Calendar + Gmail via OAuth (read, create,
  edit, delete events; read inbox, search, draft + send email, delete email
  to Trash)
- `dashboard_bridge.py` — lets tool functions push updates onto the dashboard
- `ui.py` — the optional dashboard; it starts minimized unless a safe explicit
  startup preference selects the full dashboard or orb
- `tray.py` — the system tray icon, for running with no console window
- `config.py` — loads your API key from `.env`
- `test_voice.py` — standalone text-to-speech check, no mic/API needed
