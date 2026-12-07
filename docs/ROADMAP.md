# ROADMAP.md — Making this the best JARVIS

Written 2026-07-15, after the full-codebase audit and 16-bug fix pass
(PROJECT_STATE §-22). Ordered by impact-per-effort within each tier.

---

## Tier 0 — Do before anything else (unblocks everything)

**0.1 Repair the environment split.** The log shows launches failing on
`numpy`/`webview` because start_jarvis.vbs runs the broken venv while your
deps live in system Python. Delete `venv/`, then:
`py -3.12 -m venv venv && venv\Scripts\pip install -r requirements.txt`.
Every "works on one launch, breaks on the next" mystery traces back here.

**0.2 Move off OneDrive + adopt git.** The sync causes the recurring §0.5
truncation hazard, and it's uploading your `.env` API key, conversation
databases, and full transcript logs to the cloud. Move to `C:\dev\jarvis`,
`git init`, and `.gitignore`: `.env`, `*.db`, `*.log`, `*.wav`, `*.mp3`,
`venv/`, `__pycache__/`, `diagnostic_exports/`. Every milestone note says
"the live folder is not a Git repository" — one bad edit with no history
loses real work.

**0.3 Run the test suite + `python -m compileall .` on the real machine**
after 0.1. 208 tests exist; make them a launch habit (a pre-run check in
start_jarvis.vbs could refuse to start on a failing compile).

**0.4 Clean house.** Delete `Jarvis_ui - Copy`, `voices - Copy`,
`# JARVIS Project Analysis - Copy`, the `.zip`, `*.mp3.mp3` duplicates —
the folder is 1.1 GB and most of it is copies.

---

## Tier 1 — The JARVIS illusion (latency + voice)

This is where "impressive demo" becomes "feels alive." The illusion is 90%
response latency and interruption quality.

**1.1 Local wake word.** _(DONE 2026-10-08: openWakeWord "hey jarvis", see PROJECT_STATE §-36.)_ `wait_for_wake_word` currently sends mic audio to
Google STT every ~5 s all day — slow, quota-hungry, network-dependent, and a
privacy leak. Swap in **openWakeWord** or **Porcupine** (both free, offline,
<200 ms). Train/pick a "Jarvis" model; only run real STT after the wake.
This is the single biggest upgrade available.

**1.2 Streaming sentence-pipelined TTS.** speak() synthesizes the entire
reply before the first sound. Split the reply on sentence boundaries and
synthesize sentence N+1 while N plays (Piper is fast enough locally).
Perceived latency drops by seconds. Pair with streaming Gemini responses
(`send_message_stream`) so the first sentence starts speaking while the rest
is still generating.

**1.3 Local STT: faster-whisper.** Google's free STT is the source of the
mishears ("hey jar"), the URLError crash class, and per-utterance network
latency. `faster-whisper` small/int8 runs real-time on CPU, handles "Jarvis"
reliably, works offline. Keep Google as fallback.

**1.4 Real barge-in via echo cancellation.** The RMS threshold will
false-trigger off Jarvis's own speaker output. Options in order of effort:
subtract/gate while output amplitude is high (you have the playback buffer);
WebRTC APM (`webrtc-audio-processing`); or Windows' own AEC via WASAPI
loopback comparison. Until then the honest fix is documented: headphones.

**1.5 Voice activity detection instead of fixed timeouts.** `silero-vad`
(tiny, local) tells you *when speech ends* — no more 1.1 s pause_threshold
compromise between "cuts me off" and "feels laggy."

**1.6 Speaker identification (stretch).** `resemblyzer`/`speechbrain`
embeddings so JARVIS knows it's *you* — greet by name, refuse destructive
commands from other voices, per-person context. Very JARVIS.

---

## Tier 2 — The brain (quota, memory, agency)

**2.1 Fix the quota problem structurally.** _(2026-10-08: free Gemini model ladder + free tool-capable backup providers, see PROJECT_STATE §-36.)_ Free-tier flash-lite driving a
90-tool agent is the ceiling you keep hitting (429 spirals in the log).
Options: (a) pay-as-you-go on the same models — Gemini Flash is cheap; (b)
route to a local model (Ollama + Llama/Qwen 8B) for chat/summarization turns
and keep Gemini for tool-calling turns; (c) expand `router.py`'s local tier
to cover more deterministic intents (timers, unit conversion, arithmetic,
"open X and Y" compounds). The providers/ abstraction from Milestone 8 makes
(b) a clean adapter, not a rewrite.

**2.2 Semantic memory (RAG).** Keyword recall was the right v1 call; you've
outgrown it. Add local embeddings (`sentence-transformers`, all-MiniLM) over
the existing memory_system SQLite — a `memory_vectors` table, cosine search
merged with the current keyword results. No new DB engine, keeps the
compatibility-first design. "What did I say about my Access project last
week" should just work.

**2.3 Proactivity engine.** JARVIS's defining trait is speaking *first*.
You already have the pieces: reminders, feeds, sysinfo ticker, diagnostics,
automation triggers. Add a small rules layer: morning briefing on first wake
of the day (calendar + assignments + news + system health — Block 39),
"your battery's at 15%", "you have class in 20 minutes", "that download
finished." Gate it behind a do-not-disturb setting and per-category opt-ins
so it stays butler, not nag.

**2.4 Conversation summarization for context.** `_seed_history` replays raw
turns; long histories eat tokens and quota. Use the memory_system's session
summaries: seed with a rolling summary + last N raw turns.

**2.5 Task follow-through.** The planner does deterministic compounds; the
next level is Gemini-planned multi-step goals with checkpoints ("research X,
save a brief to a file, remind me tonight") using the existing plan/task
state machine, with the verification engine confirming each step.

**2.6 Self-healing.** Diagnostics (M19) can detect; let it *act*: on a
failing subsystem, attempt the known remediation (re-init mixer, reopen
camera, rebuild chat) once, then report. The crash-recovery safe mode is
already the pattern.

---

## Tier 3 — The body (screen, hands, presence)

**3.1 Continuous screen context (opt-in).** _(DONE 2026-10-08: screen watch, see PROJECT_STATE §-37.)_ look_at_screen is per-request;
a JARVIS that *already knows* what you're working on feels psychic. A
low-frequency (30–60 s) screen OCR (local `rapidocr`/`tesseract`, never
uploaded) feeding the ambient context line = "I see you're stuck on that
Access form — the subform link fields are the usual culprit." Strictly
opt-in with a visible indicator, honoring the existing capture-exclusion
design.

**3.2 Click-by-description.** _(DONE 2026-10-08: computer.operate closed loop, see PROJECT_STATE §-37.)_ Instead of Gemini guessing coordinates from a
downscaled screenshot (the DPI-scaling footgun in §-2.3), use Windows
UIAutomation (`pywinauto`/`uiautomation`) to find named buttons/fields and
click them precisely. Falls back to vision coordinates only when UIA can't
see the control. Safer *and* more capable.

**3.3 Multi-monitor + DPI awareness.** The known assumption (CSS px ==
client px, DPI-unaware) is the first thing that breaks on a scaled display.
Declare per-monitor-v2 DPI awareness and scale embed/orb coordinates through
the monitor provider you already built in M17.

**3.4 Gesture vocabulary.** You have pinch-click and point; add swipe
(dismiss widget), palm (emergency stop — very JARVIS), two-hand resize.
The MediaPipe plumbing is already there.

**3.5 Presence polish.** Idle "breathing" animation on the core ring;
subtle audio cues (the HUD chirps) via pygame channels; time-of-day theming
(dimmer palette at night). Cheap, huge vibe payoff.

---

## Tier 4 — The ecosystem

**4.1 Phone access.** _(Partly DONE 2026-10-08 via a Telegram bot instead -- works away from the LAN, see PROJECT_STATE §-36.)_ A tiny FastAPI + websocket server (LAN-only, token
auth) + PWA: talk to JARVIS from your phone, see the dashboard, get
proactive pings when away from the PC. This is the "JARVIS is everywhere"
moment.

**4.2 Home control.** If you have any smart devices: Home Assistant's REST
API as a tool ("dim the lights", "what's the temperature"). HA does the
device zoo; JARVIS does the voice.

**4.3 Spotify tool.** media_control does play/pause; spotipy adds "play my
focus playlist", "queue something like this." Music-by-voice is a daily-use
feature.

**4.4 File/document ingestion (Block 31).** PyPDF2/python-docx →
memory_system: "read this PDF and remember the key points" pairs perfectly
with 2.2's semantic search over your coursework.

**4.5 The held Gemini blocks worth building** (from §-2.7, still good):
22 storage sanitation (no deps), 27 process killer + 34 global push-to-talk
hotkey (small, high utility), 25 yt-dlp (also fixes video playback
permanently — download & play locally, no embed restrictions), 29 fernet
credential vault (needed before any tool touches more accounts).

**4.6 Plugin ecosystem.** The M15 SDK exists — dogfood it: ship weather,
Pomodoro, and a class-schedule plugin as reference implementations, then the
approval UI it's waiting on.

---

## Tier 5 — Trust (what keeps the sci-fi dream from a real disaster)

- **Undo ledger:** every mutating tool records its inverse (file → Recycle
  Bin restore path, clipboard → previous value). "Jarvis, undo that."
- **Voice-confirm hardening:** confirm() is fixed, but for run_command /
  shutdown / permanent delete, echo the *exact* target back and require the
  confirmation to name it ("yes, delete the essay").
- **Session privacy:** a "private mode" phrase that pauses conversation
  logging and memory writes until dismissed.
- **Secret hygiene:** the security/ redaction layer exists — add a sweep
  that greps jarvis.log on rotation so transcripts never retain keys.
- **Watchdog:** a second tiny process (or scheduled task) that restarts
  JARVIS if the main process dies, so "always-on" is actually true.

---

## Suggested order of attack

1. Tier 0 entirely (an afternoon, removes daily pain).
2. 1.1 wake word + 1.2 streaming TTS (the two biggest feel upgrades).
3. 2.1 quota structure + 1.3 local STT (kills the 429/mishear classes).
4. 2.3 proactivity + 2.2 semantic memory (the "it's alive" tier).
5. Then pick from Tiers 3–5 by mood — 3.2 click-by-description and 4.1
   phone access are the standouts.
