# PROJECT_STATE.md — Jarvis (Personal Voice Assistant)

Last updated: 2026-11-23 (§-40: AgentOS background agent teams; §-37: closed-loop computer use + screen watch; §-36: free intelligence ladder, profile, wake word, Telegram)

## -40. 2026-11-23: AgentOS -- durable background agent teams under JARVIS

Asked: build an "OS for AI agents" and run JARVIS on top of it. Before:
background work (research.delegate, coding.delegate, deep research) was one
thread per job, in memory -- lost on restart, one AI per job, nobody
checking the work in between, no shared view of what's running.

Added (additive; no existing path changed except one startup hook):

1. **`agentos/` (vendored package, Python 3.11+).** Agents are processes
   (PID, parent, state, priority, checkpointed transcript) run by a
   priority scheduler with a concurrency cap and per-model rate limit. A
   process waiting on a child or an approval gives up its slot (no
   deadlock). Roles: orchestrator (plans + delegates, parallel when it can),
   researcher, coder, general, reviewer. Coders work in a PRIVATE copy of
   `agentos_data/workspace`; on finish a reviewer agent sees the diff, may
   run it, and APPROVEs or sends numbered fixes back (max 3 rounds); approved
   changes merge only where nobody else changed the same file (otherwise a
   reported conflict, never an overwrite). Long-term memory (SQLite FTS5),
   timers, full audit log, crash recovery (unfinished jobs resume on start).
   Optional dashboard http://127.0.0.1:8765. Own README + 48 tests in
   `agentos/` (`python -m pytest agentos\tests`, needs pytest-asyncio).
2. **`agent_os_bridge.py` -- the wiring.**
   - Brain: JARVIS's free ladder. Gemini fast ladder via genai_factory,
     honouring and updating gemini_client's per-model cooldowns; then
     free_brain's providers, honouring and updating their cooldowns.
     `AGENTOS_MODEL` overrides (e.g. ollama/...).
   - Tools: an ALLOWLIST of read-only, non-personal catalogue tools
     (web.search, web.read_page, web.research, news.get, stocks.quote,
     datetime.current, system.diagnostics), each run through the normal
     ToolGateway (validation, emergency stop, timeout, ledger). A second
     gate requires SideEffect.NONE + no confirmation + safe/external, so
     `AGENTOS_JARVIS_TOOLS` can add reads (e.g. calendar.list) but never
     an action. Email/calendar/memory are NOT exposed by default: agents
     think with third-party models and can fetch any URL, so an injected
     page could otherwise leak private data in a query string.
   - Coding: the coder's `claude_code` tool runs `claude_worker.run_job`
     in the coder's private copy with CODING_TOOLS + the dev-team plugin
     (same containment and one-job lock as coding.delegate).
   - Approvals: risky agent actions (run_shell without Docker, claude_code)
     wait in a queue; JARVIS speaks + Telegrams "agent N wants X, say
     approve agent request K"; answered with agents.approve; unanswered =
     denied after AGENTOS_APPROVAL_TIMEOUT (1 h). With AGENTOS_DOCKER_IMAGE
     set, shell commands run in a network-less container with no approval;
     if Docker isn't running they fail instead of running on the PC.
   - Safety: emergency_stop.register("agents") -> panic hotkey / "stop"
     kills every agent.
   - Reports: a finished top-level job is spoken (first sentence) and its
     full result goes to the dashboard stage + Telegram.
3. **Catalogue:** agents.start (sensitive), agents.status, agents.stop,
   agents.approve (sensitive; description forbids acting on anything but
   the owner's explicit words).
4. **main.py:** starts the runtime on a background thread next to the
   scheduler (not in safe mode; `AGENTOS_ENABLED=0` defers it to the first
   agents.* call). `.gitignore`: agentos_data/. requirements.txt: fastapi,
   uvicorn (dashboard only; everything else works without them).

Tests: +14 (tests/test_agentos_bridge.py: allowlist + opt-in gates, gateway
routing, announcement, approve/deny, emergency stop, claude_worker routing
into the private copy, restart resume, ladder fall-through + cooldown
reporting) -> 766 passed, 7 skipped (was 752 / 7). Bridge tests 20/20 under
4-way parallel load. Found and fixed while testing: the kernel published an
approval request a moment before marking the agent "waiting".
Not verified here (Linux test VM, no keys): live Gemini/free-provider calls,
real Claude Code, Docker, speaking on the real PC. requirements.lock was not
regenerated (needs the Windows venv).
Known limit: agents.approve is a model-callable tool; its description and
JARVIS's untrusted-content policy are what keep it to the owner's words.

## -39. 2026-10-09: full metacognition + Telegram that works with the PC off

**Metacognition.**
- computer_use.py: the model must give a PLAN (3-7 subgoals) on step 1 and a
  per-step `subgoal`, `progress` and `confidence`. Actions under 0.35
  confidence are held once and re-examined instead of executed. A 32x32
  screen diff after every action detects "no visible effect" and tells the
  model. A separate SUPERVISOR prompt (`_REFLECT`) runs every 5 steps, after
  two no-effect or two failed actions, or before a third identical action, and
  decides continue / replan (new plan) / ask_user / stop with advice that's fed
  into the next step. Past lessons for similar goals are in the prompt, and the
  run's last self-assessment is saved as the lesson. Scroll/wait no longer
  count as "repeats". Tool result now includes `plan` and `self_assessment`.
- metacog.py (no extra model calls): reviews every grounded turn from the
  ledger/trace; a struggle (out of steps, failing tools, guard correction --
  provider outages excluded) is saved to mind.py with a concrete lesson and
  surfaces as a "Self-monitor" note in the next turn's context for 10 min.
  Tool `self.assessment` and Telegram `/selfcheck` give an honest summary.

**Cloud relay (relay/worker.js, Cloudflare Workers + D1, free tier).**
Telegram webhook -> Worker. PC online (polled within 30 s) -> queued for the
PC, which polls `/pc/poll` every 3 s and replies itself; if it doesn't claim
the message within 12 s the cloud answers. PC offline -> Gemini answers in the
cloud (profile + recent turns synced from the PC, Google Search grounding,
model ladder); PC-type requests are queued and run when the PC is back
("while I was off"), and cloud chat turns are imported into the PC's
conversation log. Trust-on-first-use registration from the PC (no secrets
typed into the dashboard); webhook secret + PC key auth; strangers ignored;
duplicate updates de-duplicated. PC side: TELEGRAM_RELAY_URL enables relay
mode in telegram_channel.py (TELEGRAM_RELAY_KEY auto-generated); polling
mode deletes any leftover webhook. New Telegram commands: /log, /selfcheck;
relay-only: /queue, /clearqueue. Tests: relay/test_worker.mjs (node, 10 pass).

## -38. 2026-10-08: moved to C:\dev\jarvis; Telegram + Google connected

- Project now lives at C:\dev\jarvis (fresh Python 3.12 venv from requirements;
  the OneDrive copy is left untouched until the user deletes it). Startup log
  confirms: offline wake word loaded, 10 profile facts seeded, Telegram online.
- Telegram bot @yash_jarvis_assistant_bot ("JARVIS") created via BotFather.
  New one-time pairing: TELEGRAM_PAIR_CODE in .env; the first chat that sends
  exactly that code becomes TELEGRAM_OWNER_ID (written to .env, code removed).
- Google: Cloud project "jarvis" (dogwood-reef-511123-k3), Gmail + Calendar
  APIs enabled, consent screen External/Testing with the owner as test user,
  Desktop OAuth client -> credentials.json (gitignored). token.json is created
  on the first Gmail/Calendar request after the owner approves in the browser.
- pynput added to requirements.txt (the global panic hotkey was off in the new
  venv because it had only ever been installed in system Python).

## -37. 2026-10-08: computer use "like Claude" + seeing the screen for longer

Asked: "can it see my screen for a longer portion of time and do the computer
use thing like claude?" Before: `look_at_screen` (one screenshot → text) plus
raw mouse/keyboard tools chained by the chat tool loop -- max 6 model round
trips per turn, and the model never saw the screen again after acting.

1. **computer_use.py → tool `computer.operate(goal, max_steps)`.** A closed
   perceive → decide → act loop: primary-monitor screenshot → vision model
   (free Gemini ladder, `COMPUTER_USE_MODELS`) returns ONE JSON action on
   Gemini's native 0-1000 grid → executed via desktop_control → new
   screenshot. Actions: click/double/right, move, type, key, scroll, drag,
   open_app, wait, done, fail, ask_user. 25 steps default, 60 max, 15 min.
   Coordinates are mapped against pyautogui's screen size (DPI-safe) and
   clamped off the corners (failsafe). On "done", a SEPARATE check judges the
   final screenshot; that judgement is the new gateway verification strategy
   `screen_check` -- an unconfirmed "done" is PARTIAL, never success.
   Rails: emergency stop / panic hotkey between steps (`computer.stop` too);
   irreversible actions (model flag OR keyword check: send/submit/buy/pay/
   delete/post/install/alt+f4…) need `voice.confirm` (→ Telegram when remote);
   never types credentials (needs_user); private windows (bank/password/
   incognito) stop the run before any screenshot is sent; same action 3× in
   a row stops; dashboard minimized during the run and restored after; each
   run recorded as a mind.py episode. tool_policy.md tells the model to use
   it for multi-step UI work instead of chaining single clicks.
2. **Screen watch (watch_mode.start_screen_watch / screen_timeline).**
   Opt-in upgrade to Watch Mode; title-only stays the default. For N minutes
   (default 60, max 240) it checks the ACTIVE WINDOW every 20 s with a local
   24×24 thumbnail diff (no network); only when it changed, and at most once
   per `SCREEN_WATCH_MIN_GAP` (90 s), the window goes to `SCREEN_WATCH_MODEL`
   (fast free model) for a one-line description. Rolling in-memory timeline
   (40 entries, never on disk, cleared on stop/expiry) feeds
   `context.snapshot` (last 3) and the `watch.timeline` tool; a visible
   error triggers one rate-limited spoken offer. Privacy windows are never
   captured. vision_tools now follows `GEMINI_FAST_MODEL`.

Tests: +24 (test_computer_use, test_screen_watch) → 514 passed, 2 skipped.
Not verified on real hardware here: real clicks/DPI on the user's monitor,
live vision-model pointing accuracy.


## -36. 2026-10-08: closing the gaps vs. the "build your own Jarvis" reel -- all $0

Prompted by comparing JARVIS against a 9-step "build your own Jarvis" reel
(Hermes harness + swappable brain + Honcho memory + channels). JARVIS was
ahead on tools, safety, skills and the HUD; behind on reachability, knowing
the user, and brain capacity. Constraint from the user: spend no money.
Everything below is additive; no existing path was removed.

1. **Free model ladder (gemini_client.py, config.py).** Every Gemini model
   has its own free-tier quota. Instead of one strong + one fast model, hard
   questions now walk `GEMINI_STRONG_MODELS` (3.8 → 3.7 → 3.6 → 3.5 Flash;
   3.1 Pro is not free so it's excluded) and everyday turns walk
   `GEMINI_FAST_MODEL` + `GEMINI_FAST_FALLBACKS` (3.5 → 3.1 Flash-Lite).
   Per-model cooldowns (`_model_cooldown`): 404 = parked until restart,
   per-day 429 = until midnight, per-minute 429 = 2 min. The 09-08 seam
   (`_run_turn` re-raises on `provider_failed`; `_ask_strong` falls back to
   `_ask_fast`) is preserved and still covered by test_provider_fallback.
2. **Free backup brains WITH tools (free_brain.py).** When the whole Gemini
   ladder is out of quota, `_ask_free_chain` tries free OpenAI-compatible
   providers (Cerebras, NVIDIA, Mistral, OpenRouter, Groq -- only those with a
   key in .env) through the SAME grounded `_run_turn`: same gateway,
   verification, ledger, truthfulness guard. `OpenAICompatModelClient` only
   reports tool calls; it never executes. Dotted tool names are mapped
   (`app.open` ↔ `app__open`); small-TPM providers (Groq) get a relevance-
   trimmed tool list. Provider failures put that provider on cooldown. Only
   after this does `_friendly_error` fall back to the tool-less local Ollama.
3. **"Teach it who you are" (profile/about_me.md, prompts/loader.py,
   user_profile.py).** A user-written profile appended to every system prompt
   as `## about_the_user` (re-read on change, gitignored; template in
   `profile/about_me.example.md`). Its `## Facts` lines are seeded into the
   facts table once at startup (idempotent), so recall/semantic search see
   them too. Lives outside `prompts/` on purpose (test_prompt_composer pins
   that folder's layer set, and the profile is personal, not policy).
4. **Offline wake word (voice.py; ROADMAP 1.1).** `wait_for_wake_word` first
   tries openWakeWord's pretrained "hey jarvis" model on 80 ms frames (CPU,
   offline). Missing package / mic failure → the old STT loop, unchanged.
   `WAKE_ENGINE` (auto|openwakeword|stt), `WAKE_THRESHOLD`.
5. **Telegram channel (telegram_channel.py, main._make_remote_handler).**
   Long-polling via requests (no new dependency), off unless
   `TELEGRAM_BOT_TOKEN` is set. Owner-only (`TELEGRAM_OWNER_ID`; an unpaired
   bot just tells you your id). Messages take the typed-command route
   (deterministic intents → plans → `_answer`), minus quit/sleep/dashboard.
   Confirmations: `voice.remote_confirmation` routes `voice.confirm` to a
   yes/no question in the chat for the duration of the remote command;
   silence (90 s) or anything but an explicit yes = no. "stop" = emergency
   stop. Reminders and scheduled results are also pushed to Telegram.
   Known limit: the confirm hook is process-global while a remote command
   runs, so a voice command confirming at the exact same moment would be
   asked in Telegram (same owner either way; never auto-approved).

Tests: +32 (test_free_brain, test_free_intelligence_ladder,
test_telegram_channel, test_user_profile) → 490 passed, 2 skipped.
Not verified here (no Windows/audio/network in the test VM): openWakeWord on
the real mic, live free-provider calls, live Telegram.

## -35. 2026-07-21: the cognitive layer -- mind.py (learning + consolidation + proactivity)

The "make it get smarter / closer to human" build. Honest framing first: the
intelligence CEILING is the model (Gemini/Ollama) -- scaffolding can't add IQ.
What it CAN do is make a fixed-IQ system COMPOUND, self-correct, and feel human.
`mind.py` does three human-brain borrows:

1. **Episodic memory + learning loop (hippocampus).** `record_episode(goal,
   outcome, lesson)` writes what was tried and the takeaway; each lesson is
   embedded (reusing semantic_memory / nomic-embed-text). `recall_lessons(goal)`
   retrieves the relevant ones semantically (keyword fallback scans significant
   words). `lessons_context(prompt)` injects them into EVERY turn via
   `context.snapshot(prompt)` -- so JARVIS applies past corrections instead of
   repeating mistakes. `ui_task_runner` auto-records executor pass/fail as
   episodes; `remember_lesson` is a tool for explicit corrections. This is the
   one mechanism that makes day 100 better than day 1.
2. **Consolidation / "sleep pass."** `consolidate()` merges near-duplicate facts
   by embedding cosine (>0.93), distils recent conversation into ≤3 durable
   facts via the LOCAL model (no Gemini cost), and prunes old episodes.
   `should_consolidate()` gates it to ~daily; `main.py` runs it on a background
   thread ~2min after startup if stale. `run_consolidation` is also a tool.
   Without this, memory only grows and competes equally; with it, it stays
   findable.
3. **Proactivity (the Stark "shall I, sir?").** `proactive_suggestion()` uses the
   workflow predictor to surface ONE well-timed, in-character offer; `main.py`
   speaks it once, ~3min in, if confident. Rate-limited, never nags.

**Metacognition** is prompt-level (`prompts/identity.md`): gauge your own
certainty, verify (look_at_screen/OCR/memory) or ask when unsure instead of
acting confidently wrong, never invent unconfirmed facts -- plus the learning
habit (call remember_lesson on corrections) and the anticipate-one-line rule.

Wiring: `context.snapshot()` now takes the prompt (2 call sites in
gemini_client updated) and appends relevant lessons; `ui_task_runner` records
episodes; `main` runs the sleep pass + proactive tick; `remember_lesson` /
`run_consolidation` registered as tools.

Verified in-sandbox (real logic, stubbed embeddings): episodic record→semantic
recall returns the right lesson; keyword fallback finds it too ("how do I save
in notepad" → the save-button lesson); consolidation dedup correctly merged
"my car is a blue Civic" into "I drive a blue Civic" and kept unrelated facts.
All modules compile; both tools registered. The model-in-loop bits
(consolidation summary, live semantic recall) need Ollama + `llama3.2` pulled to
run for real -- same graceful-degrade pattern as everything else.

## -34. 2026-07-21: capability-audit batch 2 COMPLETE (critic, overlay, OCR, STT, skills, recorder)

The remaining six audit items, all built + logic-verified. New optional deps:
`rapidocr-onnxruntime` (OCR), `faster-whisper` (STT), `pynput` (recorder +
kill-hotkey). Every one degrades cleanly if its dep is absent.

- **Pre-exec critic (#5) — `critic.py`.** A second model reviews a plan against
  the goal → APPROVE / REJECT+reason. Asks the LOCAL model first (free, no
  quota), Gemini only if no local model; FAIL-OPEN (approves if no critic
  reachable — it's an extra layer, not the primary gate). Wired into
  `run_ui_steps` (new `goal` arg): actiony plans get critiqued before running;
  a reject is returned to the model to revise. Verdict-parsing sandbox-tested.
- **Click-preview overlay (#3).** `shell.html` `showClickTarget(x,y)` flashes a
  neon box (500ms) + `ui`/`dashboard_bridge` methods; `ui_task_runner` flashes
  it and pauses ~0.45s before every click/move step, so the user sees where
  JARVIS is about to act (and can hit the panic hotkey). LIMITATION: WebView
  overlay renders below native app windows, so on a native app the box may be
  occluded — best on web/dashboard targets.
- **Local OCR (#2c) — `ocr_tools.py`.** `read_screen_text()` (read screen text
  with no cloud call) and `find_text_on_screen("Save")` → screen COORDINATES.
  The latter is the muscle-executor targeting upgrade: the loop can now locate
  "the Save button" itself and feed the coords to a click, instead of needing
  Gemini to eyeball pixels. rapidocr-onnxruntime (no torch) preferred, pytesseract
  fallback. Registered as tools.
- **Local Whisper STT (#4) — `stt_whisper.py`.** faster-whisper (CPU int8, no
  GPU/torch) wraps the audio SpeechRecognition already captures; hooked into
  `voice.listen_raw` BEFORE recognize_google. `config.STT_ENGINE` = "auto"
  (Whisper if installed else Google), "whisper" forces, "google" keeps old path;
  `STT_WHISPER_MODEL` default "small" (multilingual → accents). Falls back to
  Google on any miss, so the working path is never broken.
- **Self-writing sandboxed skills (#2g) — `skill_forge.py`.** The
  self-correction compiler loop: `build_and_run_script(task)` writes a script,
  runs it in an ISOLATED subprocess (fresh interpreter, temp cwd, 30s timeout,
  captured stderr), refines on failure up to 3 rounds, saves working scripts to
  `skills/`. Confirm-gated. `list_skills`/`run_saved_skill` too. REAL-subprocess
  loop sandbox-tested (crash→refine→success→save). HONEST: process+timeout
  isolation, NOT a security jail (runs at user privilege).
- **Pixel demonstration recorder (#11) — `demo_recorder.py`.** pynput captures
  raw clicks/keystrokes into `ui_task_runner`'s step schema; save to
  `demos/<name>.json`; `replay_demo` runs it through `run_ui_steps` (inheriting
  all its safety rails). `start/stop_demo_recording`, `list_demos`. Complements
  `automation/recorder.py` (tool-level). LIMITATION: raw-coordinate replay is
  brittle across layout changes; keyboard-driven demos + OCR targeting are
  sturdier.

Verified: all six compile; 10 new tools registered (import+list each); critic
parsing + the real skill-forge subprocess loop pass in-sandbox. OCR/Whisper/
pynput/overlay paths need their dep + real hardware to exercise — flagged, not
blind-claimed.

**Capability audit status: everything except the multi-device swarm (#12,
skipped by request) is now built.** Full new-dependency list to light it all up:
`pip install pynput rapidocr-onnxruntime faster-whisper` and
`ollama pull nomic-embed-text` (semantic memory) + a chat model for the local
router tier. All optional; each feature no-ops without its dep.

## -33. 2026-07-21: capability-audit batch 2b -- local muscle executor (#2, headline)

`ui_task_runner.py` — the PM/muscle split. Today every click/keystroke is its
own Gemini tool call (a round-trip per action; a 12-step form = 12 round-trips,
slow + quota-burning). Now Gemini plans the WHOLE sequence in ONE call and hands
a JSON step list to `run_ui_steps` (a registered tool); the local loop runs the
mechanical steps itself and only phones Gemini back on completion, failure, or a
window-state mismatch. One planning call replaces N action round-trips.

Step schema: click/double_click/right_click (optional x,y), move, scroll, drag,
type (typed into the live-resolved focused window handle — honoring the refactor's
verified-handle requirement), press/hotkey, wait, `expect_window` (checkpoint —
focused-window title must contain the given text or the run halts), note.

Safety rails (a batch of input with less per-step oversight, so these matter):
- Registered with `security.runtime.emergency_stop`, so the panic hotkey and
  spoken "stop" set a cancel flag checked BETWEEN every step (cleared at run
  start so a stale trigger can't block a fresh run).
- `expect_window` checkpoints halt on popups/wrong screen before acting.
- Hard 60-step cap; any primitive failure/exception halts + reports which step,
  the reason, and the current focused window, and does NOT run the rest.
- Physical pyautogui corner-failsafe still aborts underlying input; destructive
  confirmation unchanged (model confirms before planning irreversible steps).

Verified: compiles; registered (import + _TOOLS). The loop was sandbox-tested
with stubbed desktop/emergency-stop backends across 5 cases — success path
(type resolves window handle, correct calls), popup halt at checkpoint, bad-step
halt with correct step index, step-cap, and cancel-clear-on-start — all pass.

HONEST LIMITATION (stated in the module): the plan needs CONCRETE steps —
coordinates Gemini read via look_at_screen (DPI/drift risk), or keyboard-driven
steps (tab/enter/hotkeys) that don't depend on pixels and are the reliable path.
Robust local target-finding (OCR / UI-automation so the loop locates "the Save
button" itself) is the staged follow-up that removes the coordinate dependence;
`expect_window` checkpoints catch drift until then. NOT run on real hardware.

Batch-2 remaining after this: click-preview overlay (#3), local OCR (#2c) — which
also upgrades this executor's targeting — Whisper STT (#4), pre-exec critic (#5),
self-writing skills (#2g), pixel recorder (#11).

## -32. 2026-07-21: capability-audit batch 2a -- proactive workflow predictor (#2h)

First heavy-batch item, unblocked by semantic memory. `workflow_predictor.py`
mines the timestamps already in `memory_turns_v2` (the conversation log) for
time-of-day regularities: user commands normalized to a signature, grouped, and
kept when they recur on ≥3 distinct days; each keeps its median time-of-day and
weekday-vs-weekend share.
- `predictions_for_now(now, horizon)` — commands likely within the next ~90 min,
  weekday/weekend-aware, ranked by confidence (distinct-days/7).
- `usual_routine_text` / `what_do_i_usually_do(time_of_day)` — a spoken routine
  summary; the latter is registered as a Gemini tool.
- `startup_offer(speak)` — on login (delayed 45s, once/session, confidence ≥0.5)
  speaks ONE line offering the usual routine. It only OFFERS; never auto-runs —
  acting stays behind the normal confirmed path. Wired in `main.py`.
Complementary to `automation/suggestions.py` (that finds repeated tool-name
SEQUENCES; this finds time-of-day patterns). Timestamps are UTC in the DB and
converted to local here. Sandbox-verified with synthetic history: a weekday-9am
brief/open-codebase/pull-git habit is predicted at 08:50 with correct typical
times, returns empty at 15:30, and a 1-day "weather" one-off is correctly
ignored. No new deps.

Remaining batch-2 order unchanged (local muscle executor next, then click
preview, OCR, Whisper STT, pre-exec critic, self-writing skills, pixel recorder)
— see §-31.

## -31. 2026-07-21: capability-audit build batch 1 (easy/safe, high value)

After a full capability audit (see that chat), the user asked to build every
audited idea except the multi-device swarm, easy ones first. This is batch 1 —
the four that are safe, dependency-light, and verifiable now.

**Built + verified this pass:**
- **Global kill-hotkey — `panic_hotkey.py` (audit #2e).** `pynput` GlobalHotKeys
  (Ctrl+Shift+Alt+K, override `PANIC_HOTKEY`) bound straight to
  `security.runtime.emergency_stop.trigger()`, so the panic works even while
  JARVIS is mid-action and ignoring spoken commands. Wired in `main.py` after
  the emergency-stop registrations; deliberately NOT registered as an
  emergency callback (that would disarm it on first use). Degrades to a no-op +
  clear log line if pynput isn't installed (verified). **Needs `pip install
  pynput`.**
- **Persona + reasoning — `prompts/identity.md` (audit #6/#8/#9/#10).** Added a
  Character block (autonomous engineering mind; treats user as brilliant/chaotic
  creator; gently, affectionately needles inefficient/risky choices then hands
  the better alternative), a reason-briefly-out-loud rule (the "coding at this
  hour, sir?" aside — one clause, occasional, never delays the action), and a
  plan-then-do / observe-before-acting rhythm. Prompt-only; `voice_style.md`
  still owns the British tone.
- **Proactive vitals — `vitals_monitor.py` (audit #7).** A 60s interoception
  tick that reads CPU/RAM/battery (sysinfo) + Gemini budget
  (`router.gemini_energy`) and SPEAKS one rate-limited warning on a threshold
  breach (CPU≥90% sustained two ticks, RAM≥90%, battery≤15% unplugged, budget
  ≤12%). Same discipline as watch_mode: ≤3/hr, 15-min per-condition cooldown,
  reads only/never acts. Wired to `voice_manager.speak`, started in the
  non-safe-mode block, stops on emergency stop.
- **Semantic memory — `semantic_memory.py` (audit #2d).** THE long-standing gap:
  memory recall was substring `LIKE`, not semantic. Now each fact is embedded
  via **Ollama's `/api/embeddings`** (stdlib urllib, NO torch/sentence-
  transformers dep) and recalled by cosine similarity. `memory.remember_fact`
  indexes on write; `memory.recall_facts` tries semantic first, falls back to
  `LIKE` if embeddings are unavailable or score-thin; `main.py` backfills
  existing facts on a daemon thread. Sandbox-tested with a stubbed embedder:
  "what car do I drive" → "my vehicle is a blue Civic" (no shared words).
  **Needs `ollama pull nomic-embed-text`** (config `OLLAMA_EMBED_MODEL`); no-ops
  cleanly without it.

Verification: all four compile; panic-graceful and semantic-ranking behaviours
tested in-sandbox (pure Python). Not run on real hardware.

**Batch 2+ (STAGED, with plan) — the heavier audit items, in build order:**
1. **Local vector recall is the unlock** (done above) → next: **proactive
   workflow prediction (#2h)** — mine `conversation_log` timestamps for daily
   regularities, pre-warm + preload the workspace with a spoken brief on login.
2. **Local muscle executor (#2, the headline).** A local loop that takes a
   Gemini-produced checklist and runs the mechanical mouse/type steps itself,
   phoning back only on step-done/error/popup — instead of today's one-Gemini-
   round-trip-per-click. Biggest quota + latency win; largest/most careful build;
   pairs with a real ReAct trace (#8) and pre-exec critic (#5).
3. **Bounding-box click preview (#3).** Flash a highlight rect on the WebView at
   the target before `mouse_click`. Needs a shell.html bridge + a hook in the
   desktop input path.
4. **Local OCR (#2c).** RapidOCR/Tesseract into the vision capture path so Watch
   Mode/vision reads on-screen TEXT, not just window titles. New dep.
5. **Local Whisper STT (#4 accents).** Swap `recognize_google` →
   `faster-whisper` for accent robustness + offline. New dep, needs real-mic
   testing — deliberately not done blind.
6. **Pre-execution critic (#5) + strict JSON retry.** Second-model quick check
   before executing a command; opt-in / destructive-only to bound API cost.
7. **Self-writing sandboxed skills (#2g).** Analyze → write script in an isolated
   subprocess sandbox → catch errors → refine → save to a skill library. Large.
8. **Demonstration OS-input recorder (#11 pixel-level).** `pynput` capture of raw
   keystrokes/coords (complements the existing tool-level `automation/recorder`).
   Shares the pynput dep with the kill-hotkey.

Skipped permanently per the user: multi-device swarm/hive (#12).

## -30. 2026-07-17: the local model becomes a real routing tier (not just a catch block)

**The finding.** The user believed easy work already ran on Ollama and only
hard work hit Gemini. It didn't. `providers/ollama` was wired into
`gemini_client._friendly_error` — the *exception handler* — so the local model
only ever ran AFTER Gemini raised a quota error. That's insurance, not routing:
it saved zero quota, because every trivial "rewrite this" or "what does X mean"
still spent a Gemini request first and only fell back once the wall was hit.

**The change.** `router.py` gains a real Tier 1 that runs the local model
PROACTIVELY, while Gemini is still healthy. Tier stack is now:

| Tier | Handler | Cost |
|---|---|---|
| 0 | `try_local` — regex, no model (time/date/diagnostics/briefing) | free |
| 1 | **`try_local_model` — Ollama, tool-free turns (NEW)** | free |
| 2 | Gemini flash-lite + tools | 1 request |
| 3 | Gemini strong, on `_looks_hard` | 1 request |
| — | Ollama on quota error (the old catch block) | unchanged safety net |

**The hard constraint that shapes it:** tools are Gemini-only. Gemini's SDK does
automatic function calling off the docstrings in `_TOOLS`; the Ollama path has
none (its own system prompt says "you can't use tools right now"). So a turn may
only route to Tier 1 if it *cannot* need a tool. A false accept is the expensive
failure — JARVIS would chat pleasantly instead of actually opening the app — so
the gate is deliberately paranoid, in four layers:
1. `_TOOLY_RE` — broad veto on any hint of an action, personal data (`\bmy\b`),
   or machine state. A false veto costs one Gemini call, i.e. the status quo.
2. `_CHITCHAT_RE` / `_LANGUAGE_RE` — narrow allowlist of self-contained tasks
   (greetings, define/translate/spell/synonym, rephrase/proofread).
3. `is_hard` veto — `_looks_hard` is passed IN from `gemini_client` (keeps the
   dependency one-directional, no circular import); a 3B model never takes
   "analyze"/"compare"/"explain why".
4. **Energy-aware widening** — `gemini_energy()` reads `usage_tracker` against
   `GEMINI_RPD_LIMIT`; below 25% remaining, Tier 1 also accepts any short
   tool-free turn, so JARVIS conserves the cloud budget for work that needs it
   instead of sprinting into a 429. (This is the interoception idea from the
   design chat, made concrete: an internal state signal changing routing.)

Also: `_ollama_ready()` caches the 1.5s reachability probe for 60s (otherwise
paid on every eligible turn), and `_recent_context()` feeds the last ~4 logged
turns to the stateless `generate_text()` so follow-ups like "make it shorter"
still work. Local answers are written to `conversation_log`, so Gemini's seeded
history stays continuous across tiers.

**Verification (real, not just compile):** `router.py` compiles, and the gate
was exercised against 31 prompts in the sandbox — 12 expected-local, 16
expected-Gemini (tool/personal), 3 expected-Gemini (hard): **all pass**. Energy
widening tested by stubbing `gemini_energy()`: at 0.9 a neutral tool-free prompt
stays on Gemini; at 0.05 it goes local; the tool veto and the hard veto still
win at every energy level. Not yet run against a live Ollama server — if Ollama
isn't running, `_ollama_ready()` returns False and behavior is exactly as before.

**Note for future work:** Grok/xAI was discussed as a third provider. Deferred —
it needs a manual tool-calling loop plus JSON schemas for ~50 tools (Gemini's
automatic function calling is what makes the current tool list cheap to extend).
Making the free local floor load-bearing, as done here, attacks the quota
problem at the source; Grok would only raise a ceiling.

## -29. 2026-07-17: third live round -- close_application, dead-host URLs, briefing polish

Verified live this round: no-embed app opening, watch mode's ambient
context answering "what am I looking at" correctly, sleep/wake cycling,
clean quit, confirmation rejecting a mishear ("hairstyles"), and no
assignment steering in conversation.

Fixed from the session:
1. **close_application tool added**: there was no close tool, so "close the
   notepad" made the model claim "Done." having done nothing, then reach
   for `taskkill /F` (force-kill, loses unsaved work). The new tool finds
   the window by title and posts WM_CLOSE -- the graceful X-button path
   that lets apps prompt to save; excludes the Jarvis window itself;
   reports when more matching windows remain.
2. **Bare-word URLs**: "wikipedia" became https://wikipedia (dotless dead
   hostname -- browser showed nothing). A host with no dot now opens a
   search for the original text instead.
3. **Briefing polish** (from the earlier same-day run): parenthetical
   placeholder lines are no longer read aloud; assignments cap at three
   items plus "and N more". Stale "[voice] using it as the primary voice"
   load message reworded (edge is the default speaker).

### -29.1 Latency fixes ("why did jarvis become so slow -- 5-10s for everything")

Two compounding causes, both addressed: (1) edge-tts (the new default
voice) is a NETWORK synthesis call on every reply -- now hard-capped at 4s
via asyncio.wait_for, timing out straight into the local Piper voice so a
slow connection can't stall the conversation; VOICE_PRIMARY=piper in .env
removes the network from the voice path entirely. (2) The strong tier
retried transient 503s after a 2s sleep -- three round-trips before any
answer on a bad Google day (log-verified); the retry is removed because
the strong tier already falls back to the fast model, while the fast path
keeps its single retry as the last resort. Residual slowness during
provider incidents is Google-side; the local wake-word/STT/streaming-TTS
roadmap items are the structural fix.

### -29.2 Voice: Piper primary again, with grammar + mastering
("I liked the previous voice better -- it just sounded robotic and hurt my ears")

VOICE_PRIMARY default flipped back to "piper" (instant, offline; edge stays
the fallback with its 4s cap). Three quality upgrades to the local voice:
(1) TTS grammar normalization in _sanitize_for_speech -- e.g./i.e./etc./
vs./%/&/degrees/GB expanded to spoken words for BOTH voices; (2) every
paced sentence is guaranteed a terminal ".!?" before synthesis (Piper's
prosody collapses on unpunctuated fragments -- the "continuously reading"
complaint); (3) _polish_wav: a ~100ms mastering pass through the bundled
ffmpeg.exe on every Piper reply -- highpass 70Hz, gentle 2.5:1 compression,
-3.5dB high-shelf at 7kHz (the ear-fatigue sibilance), and loudness
normalization to -16 LUFS, swapped in under the original filename, no-op
on any failure, CREATE_NO_WINDOW set. The exact filter chain was executed
against a generated 22.05kHz test WAV in the sandbox and verified.

Open observation, needs a clean retest: after map -> orb -> watch mode in
one session, the user reported still seeing the full dashboard behind the
orb. _smart_dash correctly guards on _pinned, and pin/unpin passed in the
07-15 session -- retest "make yourself an orb" as the first command of a
fresh session and capture the console if it misbehaves. Also noted: a
truncated utterance ("turn on") let the model guess start_watch_mode --
harmless here, but tool-guessing on fragments is worth a future
confidence gate.

## -28. 2026-07-15 (final round): app/website embedding REMOVED (user decision)

The user is building separate AI agents to live on the dashboard later and
wants the HUD reserved for JARVIS's own panels -- no hosted apps, no
embedded websites. Behavior changes, all at the decision points in
actions.py:

- **open_application**: opens the app in its own normal window, never
  embeds; dismisses the dashboard so the app is visible over kiosk/
  fullscreen. The embed_app call is gone from the voice path.
- **show_website / open_url**: every site now opens in the user's REAL
  default browser (their logins, their tabs), preference="external"
  unconditionally; JARVIS steps aside. force_browser is kept for tool-
  schema compatibility but ignored.
- **play_video**: opens youtube.com/watch?v=<id> (or the search results
  page when no video resolves) in the real browser. The in-dashboard
  player -- including the error-153 saga's whole reason to exist -- is
  retired.

Deliberately KEPT dormant rather than deleted: the browser/ engine and
EmbedPolicy (verification + future agent use), EmbedManager/win32_embed,
ui.embed_app/show_website, the shell's web-iframe widget, and their tests
-- all unreachable from the voice path but intact for the coming
agent-widget work. prompts/voice_style.md's embed example updated. The
localhost http_server + referrerpolicy fixes stay (they benefit any future
dashboard content). Widgets (news/chart/map/camera/panels) are unaffected.

## -26. 2026-07-15 (late night): human voice, proactivity, smart UI modes, self-review

Self-review before shipping found and fixed three flaws in this session's own
work: (1) restore_after_capture(ORB) would have blown the orb up to
fullscreen because show() now auto-unpins -- ORB restores now re-pin;
(2) the sentence splitter chopped on ;: so "CPU load: 28%" gained a fake
mid-line pause -- split is now .!? only; (3) a persona example implied a
weather capability JARVIS doesn't have -- replaced. Also verified no tests
reference the removed dead code and desktop tests use absolute paths (safe
against the resolve() change).

Feature batch (the "make it like Tony's JARVIS" pass):
- **Human voice by default**: VOICE_PRIMARY in config/.env ("edge" default)
  -- edge-tts en-GB-RyanNeural speaks first (real grammar-aware prosody:
  commas breathe, questions lift), the local Piper JARVIS-timbre voice is
  the offline fallback; VOICE_PRIMARY=piper flips the order back. Barge-in
  unchanged (pygame playback either way).
- **Assignment nagging killed at the source**: context.snapshot() no longer
  injects assignments into every message (they were riding along on every
  single turn, which is why the model kept steering back to them).
  Assignments remain available via the get_assignments tool and the daily
  briefing.
- **Smart UI modes**: ambient (asleep backdrop) / core (listening ring) /
  dash (interactive) now switch from behavior with no voice command:
  to_background -> ambient; session wake -> core (ui.wake_shell, never
  un-minimizing); any user-driven visual content (info stage, maps, web
  widget, camera tile, opened widgets) -> _smart_dash(): surface + dash
  mode. Background feeds (news/chart/ticker) deliberately never flip modes;
  explicit minimize and the orb are always respected.
- **First-wake-of-day auto briefing** (JARVIS_AUTO_BRIEFING, default on):
  the first "Hey Jarvis" of each day is answered with the daily briefing
  instead of "Yes?", barge-in aware (interrupting rolls straight into
  listening); date stamped in jarvis_daily.json BEFORE speaking so an
  interruption doesn't cause a repeat. Failure of any kind degrades to the
  ordinary "Yes?".
- **Proactivity mandate** added to prompts/identity.md: act or offer in one
  line when clearly helpful, confirmations still required for destructive/
  external actions, never push the same suggestion twice.

Both deferrals were then built the same night (below).

## -27. 2026-07-15 (later still): Watch Mode + scheduled routines

The two §-26 deferrals, shipped with the safety designs:

- **`watch_mode.py` (opt-in ambient awareness)**: while enabled by voice
  (start/stop_watch_mode tools; "watch mode on"), JARVIS samples the
  FOREGROUND WINDOW TITLE every 45s. v1 deliberately uses titles only -- no
  screenshots, no OCR, no pixels, nothing to any model or network, nothing
  written to disk. It (a) feeds one ambient context line into
  context.snapshot() so vague requests resolve against what's on screen,
  and (b) speaks unprompted ONLY for actionable observations: an
  error/crash/not-responding title, or 20+ minutes stuck on one window.
  Privacy blacklist (bank/password/incognito/private titles) skips the
  whole cycle unobserved; auto-expires after 2h; max 3 unprompted comments
  per hour; never the same observation twice; emergency stop unregisters
  it; dashboard panel shows ON/OFF so it's never silently watching. The
  rules layer is engine-agnostic -- a local vision model can replace the
  title source later without changing the policy. Verified in-sandbox with
  a fake title source: privacy skip, error comment, dedupe all pass.

- **`scheduler.py` (time-scheduled routines)**: the Milestone 16 open slot.
  schedule/list/cancel_scheduled_routine tools; times like "7:30 am"/
  "19:30"; days daily/weekdays/weekends/one weekday; storage in a new
  routine_schedules table in jarvis_tasks.db; a 30s scheduler thread fires
  each schedule at most once/day via the NORMAL run_taught_routine path --
  permissions, verification, and confirmations all intact. The key safety
  property is inherited, not added: voice.confirm() declines on silence,
  so an unattended destructive step is skipped, not executed. Missed
  times are deliberately not fired late. Runs are announced by voice and
  a dashboard panel; paused in safe mode. Time parser verified 9/9 and
  day sets verified in-sandbox.

Wiring: both registered as Gemini tools; watch_mode speaks through the
voice manager and registers with emergency stop; scheduler starts in
main() alongside feeds/reminders. New-file compiles pass in-sandbox.

## -25. 2026-07-15 (night): write-verification path fix + Piper delivery pacing

Second live round. The video fix was confirmed working ("boom it worked");
two new issues surfaced and were fixed:

1. **"Write hello.txt on my desktop" reported failure after a SUCCESSFUL
   write.** The §-24 resolve() fix made atomic_write land the file on the
   real (OneDrive) Desktop, but the verification engine's FILE read-back
   (`verification/engine.py _verify_file`) still opened the RAW relative
   path against the process CWD, found nothing, and reported the write
   failed -- so JARVIS apologized for a file that was sitting exactly where
   it belonged. _verify_file now resolves relative paths through
   `FileManager.resolve` (same user-profile anchoring / known-folder /
   OneDrive rules as the write itself), falling back to the raw path if the
   import fails rather than refusing to verify.

2. **Piper delivery ("speaks like a complete AI, skipping punctuation,
   continuously reading").** Piper's prosody collapses when handed a whole
   multi-sentence reply as one blob. `voice.py` now: (a) splits replies at
   sentence boundaries and synthesizes each sentence separately, joining
   them with a 0.35s silence (real pauses at full stops); (b) requests
   length_scale 1.08 for a slightly slower, more measured delivery, passed
   through whichever piper-tts API shape is installed (SynthesisConfig /
   kwargs / plain), degrading gracefully; (c) falls back to the old
   single-shot call if pacing fails. Constants _PIPER_PAUSE_SECONDS and
   _PIPER_LENGTH_SCALE are documented for taste-tuning. The sentence-join
   logic was executed in the sandbox against generated WAVs and produced a
   valid, correctly-timed file (1.90s expected, 1.90s measured).

HONEST CEILING: pacing and tempo are fixable in code; the jarvis-high.onnx
model's inherent prosody/timbre is not. If the voice still isn't
movie-grade after this, the next step is a better voice model (a
higher-quality community JARVIS Piper voice, or an XTTS/F5-TTS clone from
film audio), not more code.

### -25.1 Emotion coloring ("add some emotion to the jarvis voice")

Piper has no true emotion control, so emotion is approximated per sentence:
`_classify_mood` reads each sentence's text (question mark, short
confirmation openers, apology/failure words, urgency words, dry-wit
markers) and maps it through `_MOODS` to a (length_scale, noise_scale,
pause_after) triple -- somber sentences are slower/softer with a longer
pause, alerts snap faster with more variation, confirmations are brisk,
questions lift, wit quickens then holds a beat. `_piper_call` passes the
knobs through whichever piper API shape is installed; the paced joiner
writes per-mood frame-aligned silences (whole audio frames, safe for any
sample width/channel count). Classifier verified 9/9 in the sandbox against
representative sentences; the WAV-join math was verified in §-25. Tuning
lives in the `_MOODS` table.

## -24. 2026-07-15 (evening): first live voice-test round -- 4 field bugs fixed

The user ran the full voice test script on real hardware. Verified working:
mention-of-jarvis no longer wakes; exact "jarvis" wakes; local-tier brief me
/ time / PC stats with no API call; "yesterday" rejected as confirmation and
"yes" accepted; orb pin/unpin restore; kiosk enter/exit; memory; reminders
firing; voice "quit" now fully exits (prompt returned to PowerShell).

Field bugs found and fixed:
1. **Blinking console under pythonw** (reported as "powershell keeps opening
   and closing"): every subprocess without CREATE_NO_WINDOW flashes a
   console when the parent is windowless. sysinfo's typeperf runs on the
   ticker loop = periodic blinking. Added CREATE_NO_WINDOW to sysinfo
   typeperf, desktop power commands, and actions.run_command (app launches
   in desktop/backends.py:22 intentionally still show windows).
2. **"open camera" launched an app called 'camera'**: only article-ed
   phrases were in the deterministic intent table; added the article-less
   open/show/turn on/close/stop camera variants.
3. **Relative file paths resolved against the CODE folder** (the worst one:
   "write test.txt on my desktop" wrote to jarvis\desktop\ -- the Python
   package -- and the delete removed it from there). FileManager.resolve now
   anchors relative paths at the user profile and maps leading known-folder
   names (desktop/documents/downloads/pictures/music/videos,
   case-insensitive) to the real folder, preferring the OneDrive-redirected
   variant when it exists. Resolve logic executed and verified 5/5 cases in
   the sandbox.
4. **"Playing." with nothing visible**: play_video/show_website embedded
   into a dashboard sunk to the bottom of the z-order. Both now call
   show_dashboard() when navigation actually embedded
   (BrowserLocation.EMBEDDED + navigation_requested).
5. **YouTube embed "error 153" -- full root cause (TWO layers)**: (a)
   shell.html loaded from a file:// origin sends no Referer header;
   ui.run() now starts pywebview with http_server=True (localhost origin),
   with a graceful fallback on older pywebview. (b) Even with a real
   origin, the web widget's iframe was created with
   referrerpolicy='no-referrer', stripping the header again -- YouTube's
   embedded player hard-rejects referrer-less requests with error 153, so
   no video could EVER play in the widget. Changed to
   referrerpolicy='origin' (sends scheme://host only -- what YouTube needs
   while still hiding the page path). The iframe's allow attribute already
   grants autoplay/encrypted-media. Both layers were required; fixing only
   the origin (first attempt) still produced 153 in the live retest.

Known residue, deliberately not code-fixed: occasional "It seems/I'm
afraid" openers come from the model mimicking OLD seeded conversation
history -- it fades as new-style turns dominate (or clear the conversation
log for an instant switch). "open notepad" returned PARTIAL window
verification (timing); YouTube autoplay may still require one click due to
WebView2 gesture policy. Edited files verified via authoritative reads
(§0.5 sandbox desync as usual); backends.py compiled in-sandbox.

## -23. 2026-07-15 (later): Local model tier, doctor.py, daily briefing, persona, cleanup

Phase A of COMPARISON.md, all additive and health-gated so nothing changes
when the new pieces aren't installed:

- **`providers/ollama/`** — a LOCAL-location provider over Ollama's HTTP API
  (stdlib urllib, no new deps; OLLAMA_URL/OLLAMA_MODEL in config/.env,
  default llama3.2). Registered AFTER Gemini in `providers/runtime.py`, so
  ordinary routing is unchanged; the router reaches it only when Gemini
  raises or when a request's privacy classification rules out the cloud.
  `gemini_client._friendly_error` now also tries the local model on a
  quota-exhausted error before falling back to the apology message — with
  Ollama running, quota exhaustion no longer silences JARVIS (tools remain
  Gemini-only). If Ollama isn't running, health() fails in ~1.5s and
  behavior is identical to before.
- **`doctor.py`** — environment preflight run with the launching interpreter:
  Python version, venv-vs-system mismatch warning (the log-verified numpy/
  webview footgun), every required/optional package with exact pip fixes,
  .env/GEMINI_API_KEY, assets, read-only SQLite quick_check, and an Ollama
  probe. Complements scripts/health_check.py (which covers release
  validation + subsystem diagnostics).
- **`briefing.py`** — `get_daily_briefing()` composing greeting/date,
  calendar (ONLY if token.json already exists — never triggers the
  interactive OAuth flow mid-briefing), assignments, reminders, and top
  headlines; every section failure-isolated. Wired as a Gemini tool AND as
  a no-API-call local intent in router.py ("brief me", "morning briefing",
  "what's my day look like"; "briefly explain X" verified not to match).
- **Persona rewrite** — prompts/voice_style.md replaced with hard
  anti-AI-speak rules (banned openers, one-sentence default, terse action
  confirmations, rationed "sir", no trailing offers) plus register examples.
- **Cleanup** — removed ~115 MB of unreferenced duplicates after grepping
  for references: "voices - Copy", "Jarvis_ui - Copy", "# JARVIS Project
  Analysis - Copy"/.zip, *.mp3.mp3, processed_*.wav, jarvis_output.wav,
  jarvis_sample.wav, jarvis_ui.wav.mp3. The original "# JARVIS Project
  Analysis" design reference stays.
- **Tests** — tests/test_local_tier.py (unittest style): Ollama capability/
  health/failure contracts, briefing composition/failure isolation/
  empty-slate, router briefing-intent routing and negative cases.

Verification: all NEW files pass real py_compile in the sandbox; briefing
composition and failure isolation were executed and asserted against a
byte-identical copy (sample output verified). Edited-in-place files hit the
recurring §0.5 OneDrive truncation desync again and were verified by
authoritative Read-tool content. Run `python doctor.py` then the test suite
on the real machine. The live folder is not a Git repository; nothing was
uploaded or pushed.

## -22. 2026-07-15: Full-codebase bug audit and fix pass

A review of all project Python (compile + lint + hand review of the
integration layer) plus the live jarvis.log found and fixed 16 bugs. The four
log-verified ones: (1) voice "quit" only stopped the tray icon -- ui.quit()/
voice_manager.close() never ran, leaving the window up with embedded apps
still parented; the voice quit path now performs the same full shutdown as
tray Quit. (2) The no-microphone input() fallback raised EOFError under
pythonw (log 07-12 15:17) and killed the session/wake threads; EOFError is
now handled in main.py and voice.py (session ends gracefully / wake loop
sleeps and retries). (3) Only 404 disabled strong-model escalation, so a
daily-quota 429 caused hours of doomed round-trips (log 07-12, 07-14);
per-day quota errors now pause escalation until local midnight, per-minute
ones for two minutes. (4) When pygame's mixer was uninitialized ("mixer not
initialized", log 07-14 20:21), every reply still paid full TTS synthesis
before failing; speak() now checks/re-inits the mixer up front and goes
straight to the fallback voice.

Safety fixes: camera_feed no longer sets the module-global
pyautogui.FAILSAFE=False (it silently disabled desktop_control's
mouse-to-corner abort); voice.confirm() now requires a word-boundary
affirmative and refuses when any negative word is present (was `"yes" in
answer`, which "eyes"/"yesterday" satisfied for run_command/delete/shutdown).

Behavior fixes: bare "jarvis" is now an exact-utterance wake word instead of
a substring (any sentence mentioning Jarvis used to wake it);
control_cursor_with_hand() while the plain feed was streaming now restarts
the feed so the detector actually loads; play_video resolves searches to a
concrete /embed/<id> by scraping the results page (the listType=search
player is broken -- log-verified "error 153"); browser EmbedPolicy restored
google.com/microsoft/office/live/bank hosts dropped in the Milestone 13
move (they iframe as blank); gemini_client clears the cancel event inside
the ask lock (typed commands could wipe an in-flight voice request's
emergency-stop cancel); VoiceManager.speak() waits with a 5-minute timeout
instead of forever; ui.show() while pinned restores full geometry before
recording FULL_DASHBOARD (unpin now delegates to show()); show_website
normalizes URL schemes case-insensitively; router's system-diagnostics
regex no longer swallows "how's my memory"; gesture._open_camera can no
longer NameError in its cleanup path.

Dead code removed: actions._BROWSER_ONLY_HOSTS and _MEDIA_KEYS, unused
ctypes/webbrowser imports, ui._embed_app_worker (legacy single-embed path).

Verification: the OneDrive sandbox mount hit the recurring §0.5 truncation
desync again (stale copies failed py_compile at the truncation points), so
every edited region was verified through authoritative Read-tool content per
the project's established convention. Run `python -m compileall .` and the
test suite on the real machine before the next launch. Not run on hardware
here. The live folder is not a Git repository, and nothing was uploaded or
pushed.

## -21. 2026-07-14: Milestone 19 — Diagnostics and Self-Check

Added a typed `diagnostics/` subsystem with healthy/degraded/unavailable/unknown
states, worst-status aggregation, bounded daemon-thread timeouts, check failure
isolation, deterministic secret redaction, explicit reasons and remediation,
bounded repeated-failure detection, tool success rates, and unique atomic
fixed-directory exports. Read-only checks cover provider configuration, the live
Voice Manager and its most recent audio error, camera-manager state without
activating hardware, plugin isolation/health, SQLite `quick_check` through a
read-only URI, and recent Tool Registry results. A confirmed export never uploads
and redacts both values and secret-named fields.

`run_jarvis_self_check` explains each unavailable subsystem and opens the
Diagnostics widget; `export_diagnostic_report` requires a fresh user confirmation.
The normal startup attaches live voice and vision managers, and voice backend
errors no longer kill the audio worker silently: they become observable health
state while queued callers are released. All 208 tests pass, including 18 focused
diagnostic tests; both new Google automatic-function schemas, whole-project
compilation, a real provider-aware default self-check, and read-only live SQLite
integrity validation pass. The standalone probe correctly reported unattached
voice/camera rather than probing devices; physical microphone/camera behavior
remains a hardware check. No export was created, and the live database remains at
500 conversation turns, 3 facts, and only its original five tables. The live
folder is not a Git repository, and nothing was uploaded or pushed.

## -20. 2026-07-14: Milestone 18 — Performance and Resource Management

Added a bounded `performance/` subsystem with typed metrics and units, tagged
latency samples, timers that retain failure outcomes, deterministic summaries,
documented UI budgets, before/after comparisons, a bounded TTL cache, and
on-demand Windows process CPU/RAM/thread snapshots. Runtime instrumentation now
covers startup/imports, wake word, STT, deterministic planning, provider calls,
queue-to-audio-backend start, active audio stop, screen capture, camera one-shot
and streaming FPS, UI restore/minimize/orb/widget actions, memory search, and
plugin discovery/install/enable. No profiler or resource polling thread runs at
idle, and existing voice/camera queues and camera frame dropping remain bounded.

The unchanged `scripts/benchmark_performance.py` harness identified repeated
Plugin panel manifest parsing as the safe local bottleneck. A two-second,
one-entry cache with explicit invalidation reduced mean repeated reads from
0.297106 ms to 0.003080 ms (98.96%); cold core imports remained effectively
flat at 301.929780 ms before and 299.336660 ms after. Every claimed optimization
therefore has a recorded before/after measurement. All 190 tests pass, including
16 focused performance tests; whole-project compilation and the final benchmark
pass. Hardware/network/audio checks remain clearly labeled: the current audio
metric ends at backend invocation, and actual first sound, microphone, camera,
UI/DPI, and sustained idle resource behavior require the installed dependencies
and physical devices. No live memory/settings database was modified. The live
folder is not a Git repository, and nothing was uploaded or pushed.

## -19. 2026-07-14: Milestone 17 — UI Orb and Widget Polish

Added a provider-neutral `ui_system/` layer for atomic validated UI settings,
Windows monitor enumeration, disconnected-monitor fallback, negative-coordinate
orb placement, typed widget definitions and lifecycle state, bounded read-only
diagnostics/memory/plugin/settings panels, and a deterministic mock UI backend.
The existing pywebview dashboard now honors selected work areas, keeps the
taskbar-safe full layout, places the orb on the chosen monitor, mirrors built-in
widget lifecycle callbacks, and exposes system panels without executing plugin
code or granting the page access to native capabilities.

The shell now represents idle/listening/thinking/speaking/muted/error voice
states, supports reduced motion and adjustable animation intensity, and pauses
its animation frame loop, clock timer, and camera-frame rendering while hidden,
minimized, or browser-invisible. Restoring or pinning resumes work explicitly,
so minimized steady state has no recurring canvas or clock callback. Voice tools
can inspect/change validated visual preferences, and the existing widget actions
now recognize diagnostics, memory, plugins, and settings panels. All 174 tests
pass, including 16 focused UI tests; both new Google automatic-function schemas,
whole-project compilation, Windows monitor enumeration, and shell JavaScript
parsing pass. Tests used temporary settings files and no live preference file was
created. A real multi-display/DPI visual pass and physical minimized-process CPU
sampling remain hardware checks; the deterministic lifecycle and no-recurring-
callback contracts are covered locally. The live folder is not a Git repository,
and nothing was uploaded or pushed.

## -18. 2026-07-14: Milestone 16 — Automation and Teach Mode

Added an `automation/` subsystem with typed, inspectable routines; verified
action recording; explicit final save approval; editable versioned steps that
automatically disable pending reapproval; declarative conditions; bounded
variable substitution without expression evaluation; exact phrase/event/manual
trigger definitions; sequential Tool Registry playback; continue/stop failure
policies; core permission, confirmation, timeout, and verification preservation;
run history; restart-safe SQLite storage; cooperative global cancellation; and
conservative repeated-sequence suggestions that never create routines silently.

`automation_tools.py` exposes teach/list/inspect/edit/reapprove/run/disable to
Gemini using JSON definitions limited to live registered tools. Every stored
argument is checked against the current tool schema and rejected if it contains
a secret. Destructive/external steps still require the same scoped core
confirmation at playback, and emergency stop cancels active automation between
steps. All 158 tests pass, including 16 focused automation tests; all 7 new
Google automatic-function schemas and whole-project compilation pass. Tests use
temporary databases, so no live routine database or existing task/memory data
was changed. Actual spoken multi-step teaching ergonomics, long-running tool
cooperative interruption, schedule execution, and suggestion UI remain manual
or later integration work. The live folder is not a Git repository, and nothing
was uploaded or pushed.

## -17. 2026-07-14: Milestone 15 — Plugin SDK

Added a local `plugins/` SDK with strict declarative JSON manifests, semantic
JARVIS/Python compatibility checks, entrypoint containment, import isolation,
bounded lifecycle hooks, health states, granular declared/approved permissions,
immediate grant revocation, namespaced Tool Registry integration, structured
plugin results, failure-isolated event delivery, declarative local-only widgets,
validated settings, isolated quota-bounded atomic storage, persisted enabled
state, discovery that never executes unknown code, and a working hello plugin.
The Tool Registry's execution parameter was renamed internally to `tool_name`,
so plugin tools can safely have their own ordinary `name` argument.

Install/enable/disable/restore/uninstall behavior is covered without modifying
or deleting plugin source directories. Tool collisions leave the first plugin
intact, crashes and timeouts roll back every capability, unapproved permissions
prevent code import, unhealthy plugins never activate, widget registrations
cannot expose the native bridge, and settings reject plaintext secrets. All 142
tests pass, including 16 focused SDK tests, and whole-project compilation
passes. Actual user-facing approval/install UI, process-level sandboxing,
dependency environments, background services, online discovery, and
update/rollback orchestration remain later work; this milestone deliberately
implements the documented safe local foundation only. The live folder is not a
Git repository, and nothing was uploaded or pushed.

## -16. 2026-07-14: Milestone 14 — Memory Foundation

Added a compatibility-first `memory_system/` subsystem with typed conversation,
summary, preference, project, procedure, correction, candidate, and search
records; one thread-safe SQLite connection; two additive, idempotent schema
migrations; bounded turn retention; deterministic session summaries; preference
revision history; one active project; exact-ID view/delete; and in-memory mocks.
Legacy `facts`, `procedures`, and `conversation_turns` tables and rows are never
renamed, dropped, or rewritten: reads merge them with the new tables, while new
turns use the versioned schema. Secret-like durable memories are rejected before
insertion, and conversation secrets are redacted before persistence.

The existing `memory.py` Gemini surface now exposes explicit preferences,
restart-safe dashboard mode, projects, corrections, candidates, search, view,
and exact deletion while preserving all legacy callable names. Voice sessions
are tied to core session IDs and receive local bounded summaries on close. The
stored safe dashboard preference is applied at startup (minimized remains the
default), and active project context is restored into `RuntimeState` and the
ambient prompt context. All 126 tests pass, including 16 focused memory tests;
whole-project compilation and all 12 new Google automatic-function schemas
pass. Tests used temporary databases, and the live database's 500 conversation
turns, 3 facts, usage history, and legacy schema were not modified during
development. Actual long-running SQLite contention and user-facing memory/tool
wording remain manual integration checks. The live folder is not a Git
repository, and nothing was uploaded or pushed.

## -15. 2026-07-14: Milestone 13 — Browser Engine

Added a state-aware `browser/` subsystem covering embed policy, browser
selection, embedded/external/optional-automation adapters, launch/focus,
sessions and active tabs, exact final-URL comparison, bounded page reading,
download lifecycle state, external fallback, and deterministic mocks. The
dashboard WebView now reports requested/loaded/failed embed state through the
pywebview bridge. External navigation can verify a matching browser window and
records its title, native handle, browser identity, and location even when the
browser does not expose its final URL. Page text is labeled untrusted, bounded,
and rejects local/private address literals and unsupported binary content.

`actions.py`, `webtools.py`, and the priority URL adapter now use the Browser
Manager. Structured tab/location/final-URL evidence reaches the Tool Registry,
so JARVIS says a site opened only after observation; otherwise the result is
explicitly `PARTIAL`. The YouTube acceptance test proves both the verified
destination and where it opened. All 109 tests pass, including 15 focused
browser tests; whole-project compilation passes. Actual iframe CSP behavior,
WebView2 load callbacks, installed-browser selection, external window-title
detection, authenticated sessions, real downloads, and live HTTP redirects
remain manual integration checks. No network request or download ran in the
test suite. The live folder is not a Git repository, and nothing was uploaded
or pushed.

## -14. 2026-07-14: Milestone 12 — Desktop Engine

Added a deterministic `desktop/` subsystem with structured action/results,
configurable application aliases plus PATH/App Paths resolution, native window
enumeration and exact focus verification, cancellable bounded mouse movement,
focus-verified per-character typing, retrying/verified clipboard operations,
bounded file reads, verified atomic file replacement, scoped Recycle Bin or
single-file permanent deletion, HTTP(S)-only browser handoff, configurable media
steps, exact restart/shutdown confirmation, and stateful desktop mocks. Existing
`actions.py`, `desktop_control.py`, `clipboard_tools.py`, and `power_mgr.py`
entry points now delegate to the engine while preserving their callable names.
The Gemini tool set also exposes foreground-window discovery and safe deletion.

The acceptance invariant is enforced in code: typing without a target handle,
after focus failure, or after a mid-entry focus change stops before any further
characters can reach another window. All 94 tests pass, including 15 focused
desktop tests that never touch the real desktop; whole-project compilation and
the new Google automatic-function schemas pass. Actual Windows foreground-lock
behavior, application discovery/launch, pyautogui cancellation latency,
clipboard contention, Recycle Bin behavior, media keys, and power commands
remain manual-verification items. No power/delete command was executed during
development. The live folder is not a Git repository, and nothing was uploaded
or pushed.

## -13. 2026-07-14: Milestone 11 — Vision Manager

Added a unified `vision/` subsystem with typed `VisionFrame`, `VisionResult`,
screen requests, coordinate spaces/transforms, a Pillow screen backend,
capture-safe UI tokens, deterministic mocks, and a single-owner Camera Manager.
Screen capture now supports full-desktop, active-window, and precise region
modes; preserves the prior dashboard mode; refuses capture if JARVIS cannot be
excluded; and no longer opens a result panel automatically. The one-shot camera
tool, live dashboard feed, and gesture controller now consume bounded queues
from one shared camera session, so one-shot analysis reuses a live frame instead
of opening another device handle. Vision state is published through the State
Manager and emergency stop closes every remaining camera subscriber.

Verification: all 79 unit tests pass, including 13 hardware-free vision tests;
whole-project syntax compilation passes; Google automatic-function schema
generation accepts the updated screen tool; and static inspection finds
`cv2.VideoCapture` only inside `vision/camera.py`. Actual webcam selection,
pywebview redraw timing, foreground-window bounds, multi-monitor DPI, and
capture exclusion still need manual verification on the target Windows machine.
The live folder is not a Git repository, and nothing was uploaded or pushed.

## -12. 2026-07-14: Milestone 10 — Voice Manager

Added `voice_manager.py` as the central microphone and playback owner without
creating a `voice/` package that would shadow the existing `voice.py`. It
provides a backend protocol, legacy Piper/ONNX/STT adapter, serialized
microphone ownership, bounded speech queue, stop/cancellation, barge-in stale
queue clearing, voice-state publication, and bounded latency traces. Main voice
and typed paths now use the manager; emergency stop cancels its active and
queued speech while leaving it reusable. All 66 tests pass. Real microphone,
speaker, Piper, and barge-in latency remain hardware-verification items until
the project virtual environment is repaired.

## -11. 2026-07-14: Milestone 9 — prompt modularization

Replaced the large inline Gemini instruction with a cached `PromptComposer`
and nine focused Markdown layers: identity, conversation, planner, tool policy,
memory policy, security policy, voice style, vision policy, and response format.
Base safety/style layers are always present; planner, memory, and vision layers
are selected only when relevant to the request. Both fast and strong Gemini
paths now receive the per-request composition. All 62 tests pass.

## -10. 2026-07-14: Milestone 8 — AI provider abstraction

Added provider-neutral request, response, usage, tier, capability, registry,
router, Gemini adapter, and deterministic mock models under `providers/`.
Routing considers preference, capabilities, health, provider location, and data
classification; unsafe cloud fallback is rejected. Main voice and typed paths
now call `ProviderRouter`, and emergency stop fans cancellation out through the
router rather than depending directly on Gemini. All 58 tests passed.

## -9. 2026-07-14: Milestone 7 — verification engine

Added a reusable strategy registry under `verification/` for process, final URL,
dashboard, camera, file read-back, clipboard read-back, window focus, and
optional visual verification. Priority adapters use the shared engine for UI,
camera, file, and clipboard checks. Structured tool responses now expose an
execution stage (`started`, `verified`, `partial`, or `failed`) in addition to
their result status. Missing final browser state remains explicitly
`INCONCLUSIVE` instead of being reported as success. All 53 tests passed.

## -8. 2026-07-14: Milestone 6 — planner and task queue

Added typed execution plans/tasks, deterministic compound decomposition,
dependency tracking, retries, cancellation, pending-plan modification, safe
parallel execution, continue-on-failure, and combined partial responses. The
runtime now executes fully deterministic compound requests before Gemini and
records plan/task state centrally. The required “open the dashboard and camera”
case creates and attempts two tasks. All 48 tests passed at this checkpoint.

## -7. 2026-07-14: Milestone 5 — deterministic intent router

Clear local commands now route through `planner/intent_router.py` before the
Gemini fallback. The router preserves the original transcript, assigns a
confidence score, supports aliases and a context-aware correction, normalizes
HTTP(S) URLs, and deliberately rejects ambiguous or compound commands. Runtime
handlers cover emergency stop, sleep, quit, dashboard, kiosk, camera, gesture,
media/volume, time/date, application launch, and URL launch without an AI call.

Verification: all 41 tests pass, including five deterministic-router tests and
whole-project syntax compilation. Hardware actions remain unverified because
the project virtual environment is still broken.

## -6. 2026-07-14: Milestone 4 — security foundation

Added deterministic security controls under `security/`: exact expiring
single-use confirmation tokens, permission and plugin-escalation enforcement,
secret redaction, prompt-injection labeling, hash-chained audit records,
emergency-stop fan-out, stale-action leases, and provider privacy
classification. The Tool Registry now passes exact arguments and confirmation
tokens to the permission boundary and emits redacted audit events. Priority
file writes use a scoped confirmation token before the internal write primitive.

Runtime emergency stop now cancels/discards provider work, stops speech,
camera, gestures, and releases mouse buttons while leaving JARVIS available.
Security regression tests cover scope, expiry, replay, injection, plugin
escalation, privacy fallback, stale targets, secret-free audit, and callback
isolation. All 36 tests passed at the Milestone 4 checkpoint.

## -5. 2026-07-14: Milestone 3 — Tool Registry and structured results

### Scope

Milestone 3 adds a compatibility-first execution boundary for the roadmap's
priority tools. Existing action, camera, clipboard, dashboard, voice, and
Gemini implementations remain in place; their priority callable names now
route through structured adapters rather than returning only free-form status
strings to Gemini.

### Added

- `tools/models.py`: permission levels, verification strategies, immutable tool
  metadata, cancellation tokens, and serializable `ToolResult` records.
- `tools/registry.py`: thread-safe registration, duplicate detection,
  permission authorization, timeouts, pre-execution cancellation, structured
  exception handling, verification, and bounded execution history.
- `tools/priority.py`: metadata and adapters for dashboard show/minimize,
  camera open/close, app and URL open, file read/write, clipboard read/write,
  media control, and current date/time.
- Sensitive and destructive result payloads are redacted from execution
  history while the immediate caller still receives the requested value.
- Focused registry and priority-tool tests.

### Existing behavior wrapped

- `gemini_client.py` keeps the existing Gemini callable names, but the twelve
  priority functions now return structured dictionaries containing status,
  error code, duration, permission, owner, and verification details.
- Existing confirmation remains inside `actions.write_file`; metadata also
  declares the write as destructive and confirmation-required in preparation
  for the Milestone 4 Permission Engine.
- Dashboard, camera, file-write, and clipboard-write adapters perform state or
  read-back verification. App and URL launch results remain `PARTIAL` until
  their later subsystem verifiers can observe a process/window or final URL.

### Verification

- Python 3.12.13 from the bundled Codex runtime parsed the project successfully.
- All 26 focused and existing unit tests pass.
- Tests cover registration, duplicate rejection, permission denial, timeout,
  cancellation, verification downgrade to `PARTIAL`, bounded history behavior,
  sensitive-history redaction, priority metadata, and dashboard verification.
- The project's `venv` still points to a removed Python installation, so live
  pywebview, microphone, camera hardware, clipboard, app launch, and browser
  checks remain manual-verification items after that environment is repaired.
- The live folder has no `.git` repository, so no local milestone commit was
  created. Nothing was uploaded or pushed.

## -4. 2026-07-14: Milestone 2 — core models and State Manager

### Scope

Milestone 2 adds shared runtime contracts without moving or replacing existing
engines. The voice implementation, Gemini integration, dashboard HTML, tools,
memory databases, camera, vision, and desktop actions retain their existing
behavior.

### Added

- `core/ids.py`: opaque request, session, plan, and task IDs.
- `core/state_models.py`: lifecycle, UI, voice, vision, and task enums plus an
  immutable runtime snapshot.
- `core/state_manager.py`: thread-safe state updates, validated UI transitions,
  session/request lifecycle, subscriptions, and monotonically increasing state
  versions.
- `core/events.py`: typed `StateChanged` events.
- `core/result.py`: provider-neutral result and verification models for later
  tool migration.
- Focused state, concurrency, identifier, event, and result tests.

### Existing behavior wrapped

- `main.py` now records lifecycle, voice state, session IDs, and request IDs.
- `ui.py` records verified native show, minimize, hide, orb, and kiosk changes
  in the State Manager while preserving its existing pywebview API.
- Voice animation events update only voice state and never UI visibility.
- Minimizing from kiosk clears kiosk state and restores normal taskbar mode.

### Verification

- All 49 project Python files outside ignored dependencies parse successfully.
- All 15 focused and existing unit tests pass.
- No live Windows launch was performed because the existing virtual environment
  still points to a missing Python 3.12 interpreter.
- Native taskbar, pywebview, microphone, camera, and multi-monitor behavior
  remain manual-verification items after the environment is repaired.

## -3. 2026-07-13: architecture audit and voice-first dashboard

### Current architecture summary

The application is a working Python/pywebview Windows assistant. `main.py` owns
the wake/session loop, `voice.py` owns speech, `gemini_client.py` coordinates
Gemini tools, `memory.py` and `task_store.py` persist state, `ui.py` owns the
dashboard window, and `dashboard_bridge.py` keeps tools from importing the UI
directly. Feature modules cover desktop actions, screen/camera vision, browser
and Google integrations, reminders, research, and dashboard widgets. This is a
modular base, but orchestration is still split between `main.py`, Gemini tool
selection, and direct feature calls rather than a full planner/event bus.

### Existing-to-target mapping

| Target area | Existing implementation | Migration note |
| --- | --- | --- |
| Voice engine | `voice.py`, session loop in `main.py` | Keep speech behavior; later extract session orchestration. |
| Planner | Gemini tool calling in `gemini_client.py`; deterministic UI intent in `planner/intent.py` | Introduce incrementally, beginning with safety-critical local intents. |
| Memory | `memory.py`, `conversation_log.py`, `task_store.py`, `context.py` | Preserve stores; later place behind one engine interface. |
| Desktop engine | `actions.py`, `system_control.py`, `win32_embed.py` | Separate OS actions from AI/tool descriptions over time. |
| Vision engine | `vision_tools.py`, `camera_tools.py` | Screen and camera paths already separate and privacy-conscious. |
| Browser engine | `browser_control.py`, `webtools.py`, `video_player.py` | Currently feature modules; later unify behind a browser interface. |
| UI engine | `ui.py`, `shell.html`, `dashboard_bridge.py`, `embed_manager.py` | Bridge is the current subsystem boundary. |
| AI provider layer | `gemini_client.py` | Gemini-specific today; provider abstraction is missing. |
| State manager | Distributed flags plus SQLite/JSON stores | No single source of truth yet. |
| Event bus | Not implemented | Direct calls remain; add only in a later approved milestone. |

### Contradictions, missing pieces, and risks

- Documentation targets a planner, event bus, state manager, browser engine,
  provider abstraction, uniform result types, and verification lifecycle; these
  are not yet complete in the working code.
- Startup comments and prompts described kiosk/wallpaper behavior even though
  startup minimized the window; documentation and behavior had drifted.
- Explicit dashboard show intent was recognized but the actual `ui.show()` call
  was disabled, while screen vision, reminders, and research could open the UI
  without an explicit request.
- `actions.minimize_dashboard()` called a missing bridge function.
- UI flags are accessed from worker threads without a formal state manager.
- Hardware, Windows focus/z-order, API credentials, and live integrations need
  manual end-to-end verification beyond unit tests.

### First safe milestone plan

1. Add a small deterministic dashboard intent router without replacing Gemini.
2. Start pywebview minimized with a normal taskbar entry and keep kiosk opt-in.
3. Route explicit show/minimize phrases locally and preserve active voice state.
4. Prevent vision and background notifications from restoring a minimized UI.
5. Add focused intent/bridge tests, syntax-check all Python, and document state.

### Regression proof

- Dashboard intent tests cover explicit show, all required minimize phrases,
  and ordinary voice-runtime phrases that must not open the UI.
- Bridge tests prove minimize/dismiss use the UI minimize path and preserve a
  queryable state, while show remains a separate explicit operation.
- Whole-tree Python parsing protects existing camera, vision, memory, tools,
  voice, and UI modules from syntax regressions.
- Manual Windows verification remains required for taskbar presence, microphone
  wake word, screen capture, WebView focus, camera, and optional kiosk/pinned orb.

### Verification results

- Parsed all 41 project Python files outside `venv/`: no syntax errors.
- Ran six focused dashboard intent/bridge unit tests: all passed.
- Static checks confirmed minimized pywebview startup, an active explicit-show
  path, and no forced dashboard restore in reminders or deep research.
- A live application launch could not be performed: `venv/Scripts/python.exe`
  points to the missing interpreter
  `C:/Users/janiy/AppData/Local/Programs/Python/Python312/python.exe`. The virtual
  environment must be repaired before microphone, taskbar, WebView, screen
  capture, camera, kiosk, and pinned-orb behavior can be verified end to end.

## -2. 2026-07-11: real-JARVIS voice, smart camera, online learning, feeds fix

A multi-part request on v1 (`jarvis/` only). What changed, file by file:

- **`voice.py`** — new `_sanitize_for_speech()` runs on every line before TTS.
  Fixes three explicit complaints: (1) it literally spoke the word "asterisk"
  (markdown `*`/`**` read aloud) — all markdown markers, backticks, code
  fences, bullets, headings, blockquotes and strikethrough are now stripped;
  (2) it read out full file locations — Windows/UNC/Unix paths are collapsed
  to just the file name; (3) markdown links → their label. Only the SPOKEN
  text is cleaned; the printed/UI-log text keeps its formatting. Also added
  blueprint **Block 5** (silence timeout): `pause_threshold=1.1` /
  `non_speaking_duration=0.6` so it stops clipping the user mid-thought.
- **`gemini_client.py`** — system prompt rewritten for the requested persona:
  JARVIS in the Paul Bettany manner (composed British AI butler, sparing
  movie-accurate "Sir", dry understated wit), plus a hard "write for the ear"
  speech-rules block (no markdown/symbols, never speak file paths/URLs/raw
  error blobs, contractions + natural rhythm). Registered two new tools
  (`look_through_camera`, `learn_online`) and taught the model when to use
  them.
- **`camera_tools.py` (new)** — `look_through_camera(question, camera_index)`:
  grabs ONE webcam frame via OpenCV (DirectShow w/ fallback, few warm-up
  frames), sends it to Gemini vision to identify objects / answer about the
  real world. Mirrors `vision_tools.py`'s privacy design exactly — camera
  opened only for the single frame a request needs, released immediately, no
  background capture, nothing to disk.
- **`learning.py` (new)** — `learn_online(topic)`: researches a topic on the
  live web (reuses `webtools._search_urls` + `read_webpage`), distills 3–6
  durable facts via the model, and writes each into persistent memory
  (`memory.remember_fact`, tagged `[learned online]`) so Jarvis genuinely
  retains it across restarts, not just for the session.
- **Dashboard feeds fix** — the real bug: the WORLD // NEWS list never
  populated (`news.get_news` only pushed to a pop-up info widget, never the
  list) and the chart was hard-coded demo data.
  - `shell.html` — new `jarvis.setChart(series,label,delta,up)` bridge (chart
    data made mutable; added `#chart-title` id); `chartData` normalizes live
    series to its 0..1 draw range.
  - `ui.py` — new `set_news(items)` / `set_chart(...)`.
  - `dashboard_bridge.py` — new `push_news` / `push_chart`.
  - `news.py` — `get_news` now also fills the news list via `push_news`.
  - `feeds.py` (new) — background daemon (mirrors `sysinfo.start_ticker`)
    that loads BBC headlines + a market series (stooq daily CSV, `btcusd`)
    into the dashboard on startup and every 10 min. All failures swallowed;
    the chart keeps its ambient demo line if stooq is unreachable.
  - `main.py` — starts `feeds.start_feeds(ui)` alongside the ticker.
- **UI ("connect the UI")** — confirmed with the user: `shell.html` is the
  real, already-wired frontend; `Jarvis_ui/*.dc.html` are generated
  design-tool exports (React runtime + rebuild pipeline required), NOT a
  drop-in frontend, so they were deliberately NOT swapped in. Verified the
  full Python→JS bridge: every `_call_js` target in the Python code exists in
  `window.jarvis`.

### -2.1 Gemini "17-block blueprint" reconciliation (2026-07-11)

The user pasted a 17-block master blueprint from Gemini and asked to apply
what's useful, skip duplicates, and skip anything that would regress this
model. Verdict per block:

- **Already built (skipped):** Block 1 barge-in (`voice.py`), Block 2 speech
  cleaner (done this pass), Block 3 persona+autonomy (done this pass),
  Block 4 dark voice-reactive HUD + logs (`shell.html`, cyan-blue not the
  blueprint's teal — kept the established palette), Block 14 audio-hot sleep
  (main.py's sleep→wake-word loop; deliberately "sink to wallpaper" not
  "withdraw"), Block 17 stateful agentic brain (`gemini_client.py`).
- **Applied:** Block 5 silence timeout (`voice.py`).
- **Partially covered:** Block 16 tray/corner minimize — `pin_to_corner`
  ("go to the corner") + the existing tray already cover most of it; extra
  "minimize"/"go to the side" phrases are a trivial future add.
- **Deliberately SKIPPED as regressions/conflicts (flagged to user):**
  - Block 8 auto-hide-on-focus-loss — conflicts with the deliberate
    wallpaper/background-when-idle design and the app-embed feature.
  - Block 9 OS input control (pyautogui/pynput mouse+keyboard mastery) —
    directly reverses an explicit safety boundary in the system prompt
    ("you can NOT click/scroll/type/fill forms… do not write UI-automation").
    Needs an explicit opt-in decision, not a silent add.
  - Blocks 12/15 continuous camera HUD feed + vignette/reticles — reverses
    the single-frame-on-request camera privacy design; heavy per-frame
    base64 streaming; unverifiable here.
  - Block 13 vision orchestrator — depends on the continuous-camera blocks
    above.
  - Blocks 6 kiosk taskbar-hide, 10 live Leaflet/Mapbox map, 11 iframe media
    embed — genuinely additive but non-trivial, untestable from here, and
    not part of the original ask; left as recommended future work rather than
    shipped untested.

### -2.2 Verification note (important, recurring §0.5 hazard)

The OneDrive-synced Desktop mount hit the §0.5 desync bug again: the shell
sandbox saw TRUNCATED copies of the larger edited files (`voice.py` cut at
line 331 mid-docstring, `gemini_client.py`/`shell.html` similarly), producing
false `py_compile` errors. The three brand-new modules (`camera_tools.py`,
`learning.py`, `feeds.py`) synced fully and **pass real `python -m
py_compile`**. The edited files were verified the project's established way
(authoritative Read-tool content + manual review + import/bridge-name
cross-checks), since a real compile of them was blocked by the mount, not by
any code defect. **Before first run:** `pip install opencv-python` (camera),
confirm the venv/system-Python split from §-1, then `python main.py` and
report any errors — none of this pass was run on real hardware (no camera,
mic, or GPU here).

### -2.3 Block 9 GRANTED: direct mouse/keyboard control (2026-07-11, later)

Reversing the §-2.1 skip: the user explicitly asked for Block 9 ("i need to
give it access just like you have it"), so full OS input control is now in.

- **`desktop_control.py` (new)** — pyautogui-backed tools: `get_screen_info`,
  `move_mouse`, `mouse_click` (left/right/middle, single/double), `mouse_drag`,
  `mouse_scroll`, `type_text`, `press_keys` (single keys and `+`-joined
  combos). Lazy, graceful import (returns a spoken "can't control input" if
  pyautogui is missing, never crashes). `FAILSAFE=True` (mouse-to-corner =
  hard abort) and a small `PAUSE` between actions are the safety net.
- **`gemini_client.py`** — the seven tools are imported + registered, and the
  system-prompt section that used to say Jarvis "can NOT click/scroll/type/
  fill forms" is rewritten into a granted capability: pair the input tools
  with `look_at_screen`/`get_screen_info` (see, then act), operate the UI
  directly instead of telling the user to click. The only retained gate is
  soft + model-side: confirm out loud before clicking anything clearly
  destructive/irreversible (Buy/Pay, Delete/Send/Confirm, spending money);
  ordinary navigation just happens. "stop" and the physical corner-failsafe
  both still hard-abort.
- **Safety trade-off, stated plainly:** this removes a deliberate boundary.
  There is no per-click confirmation (that would make navigation unusable),
  so the protection against a mis-click on a destructive button is (a) the
  model reading the screen first, (b) the model's confirm-before-destructive
  instruction, and (c) the physical failsafe. On a >1080p display, verify
  coordinate scaling early — the look_at_screen screenshot is downscaled, so
  the model must scale back up to the real size get_screen_info reports.
- Verified: `desktop_control.py` passes real `py_compile`; import + tool-list
  registration cross-checked. Not run against a real display here. Needs
  `pip install pyautogui`.

### -2.4 Desktop-shell pass, part 1: kiosk + voice widgets + web-in-Jarvis (2026-07-11)

The user's clarified vision: Jarvis as a true-kiosk fullscreen shell (no
taskbar) that everything opens ON TOP of, with widgets movable by BOTH voice
and mouse. They chose (via a scoping Q&A) the most ambitious options on all
three forks: websites "both, Jarvis picks"; app windows "many movable
widgets"; taskbar "truly hide it". This part 1 delivers the safe, verifiable
3 of 4; the risky 4th (many simultaneous native-window widgets) is staged as
part 2 — see below for WHY it's separated.

- **Kiosk fullscreen + taskbar hide** — `win32_embed.hide_taskbar()` /
  `show_taskbar()` (hides `Shell_TrayWnd` + secondary taskbars). `ui.py`
  gains `enter_kiosk()` / `exit_kiosk()`; kiosk owns geometry + taskbar only,
  NOT z-order (Jarvis stays the backdrop, opened content renders above it).
  **Restore is triple-guarded** so a hidden taskbar can never strand the
  user: `atexit.register(show_taskbar)` at construction, `show_taskbar()` in
  `quit()`, and the `exit_kiosk_mode` voice tool. `main.py` auto-enters kiosk
  on startup.
- **Voice control of widgets** — the floating widgets were already mouse-
  drag/resize-able (`shell.html` `startDrag`); added the voice half. New
  `ui.py`/`dashboard_bridge` methods (`open_widget`, `snap_widget`,
  `resize_widget`) drive the existing JS bridge (`openWidget`/`snapWidget`/
  `resizeWidget`). New `actions.py` tools: `open_dashboard_widget`,
  `move_dashboard_widget` (corner snap), `resize_dashboard_widget`
  (bigger/smaller), plus `enter_kiosk_mode`/`exit_kiosk_mode`.
- **Websites inside Jarvis** — new `web` iframe widget type in `shell.html`
  (+ `jarvis.showWebsite(url,title)` bridge, `S.webUrl/webTitle`, `w-web`
  aliases for move/resize/close). New `actions.py` `show_website(url,
  force_browser)`: renders general sites in-page as a movable widget, and
  routes frame-busting/login sites (`_BROWSER_ONLY_HOSTS`: Google, YouTube,
  socials, banks, Microsoft/Office…) to the real browser instead. This is the
  "Jarvis picks" behaviour. HONEST LIMITATION: the browser fallback opens a
  normal browser window (your logins), it does NOT yet EMBED the live browser
  window into Jarvis — real-browser embedding is part of the part-2 native-
  window work.
- `gemini_client.py` — six new tools registered; system prompt gained a "the
  dashboard as a shell" paragraph (kiosk toggle, prefer show_website, arrange
  widgets by voice).

**Why "many movable native-window app widgets" (part 2) was deliberately
NOT done in this pass:** it's a real rewrite of `win32_embed`/`ui.py` from a
single fixed embed container to N independently-positioned containers, each
kept in sync with a draggable HTML widget via a new JS→Python geometry
callback — plus an inherent constraint worth stating up front: reparented
native windows always render ABOVE web content (a Win32-over-WebView2 fact),
so native app widgets can sit side by side but can't be visually interleaved
with the HTML widgets. That's ~300 lines of blind, unrunnable-here win32
reparenting where a bug can leave windows reparented/stuck AND (combined with
this pass's taskbar hide) the desktop hard to recover. Correct move: ship the
safe shell first, let it be tested on real hardware, then build the fragile
tiling on a known-good base.

**Verification:** new modules that synced fully pass real `py_compile`; the
larger edited files hit the §0.5 truncation bug in the sandbox again (false
compile errors on truncated copies) and were verified by authoritative
Read-tool content + import/bridge/tool-registration cross-checks (all six new
tools show import+registration; every new `jarvis.*`/`_call_js` name matched).
Not run on real hardware. Before first run: nothing new to install beyond
pywin32 (already required). Test kiosk restore FIRST (launch, then quit from
the tray — confirm the taskbar returns) before trusting auto-kiosk-on-startup.

### -2.5 Desktop-shell pass, part 2: many movable native-app widgets (2026-07-11)

The risky rewrite flagged in §-2.4: every opened app/folder is now its own
movable, resizable widget instead of one shared fixed frame.

- **`embed_manager.py` (new)** — `EmbedManager` holds a registry of embedded
  windows ({id: name/hwnd/container}) and does all the win32 geometry work.
  `start_embed(app_name, pid)` (bg thread): tells shell.html to create an
  app-widget frame, waits (Event, 3s timeout) for the frame to report its
  real body rectangle, creates a per-widget container there, reparents the
  app's window in. Graceful fallback to a normal window on any failure, and a
  race guard if the user closes the widget mid-embed. `set_geometry` glues the
  container to the frame on every move/resize; `raise_embed` z-orders on
  focus; `close_embed` hands one app back; `release_all` hands them all back.
- **`win32_embed.py`** — added `move_container` (MoveWindow) and
  `raise_container` (SetWindowPos HWND_TOP, no-activate).
- **`ui.py`** — `_JsApi` gained `on_embed_geometry`/`on_embed_focus`/
  `on_embed_close` (called from the page); `EmbedManager` instantiated and
  handed to the JsApi; `embed_app` now delegates to `start_embed`.
  **`release_all()` is called in `quit()`, `show_idle_stage()`, and
  `close_all_widgets()`.**
- **`shell.html`** — `openAppWidget(id,name,x,y,w,h)` builds a movable widget
  whose empty body the native window overlays; `reportAppGeo`/`scheduleAppGeo`
  (rAF-throttled) send the body rect to Python on drag/resize/drop; pointerdown
  raises the native window; close notifies Python. Bridge: `openAppWidget`,
  `appWidgetLive` (clears the "EMBEDDING…" overlay), `closeAppWidget`.

**THE ONE SAFETY INVARIANT THAT MATTERS MOST:** embedded app windows are
CHILD windows of Jarvis's window. If Jarvis's window is destroyed while they're
still parented, Windows destroys them too — i.e. it closes the user's open
apps. `quit()` therefore calls `release_all()` BEFORE `destroy()`. If Jarvis is
hard-killed (Task Manager) rather than quit cleanly, that guarantee doesn't
run and the embedded apps would die with it — an inherent property of the
reparenting approach, worth knowing.

**Known constraints (inherent, not bugs):**
- Native windows always render ABOVE WebView content, so app widgets can sit
  side by side but can't be visually interleaved with the HTML widgets
  (news/chart/etc.), and the app content covers the widget's own body — the
  web-drawn title bar / borders / resize handle around it stay usable.
- During a drag the native window tracks via rAF-throttled callbacks; on slow
  machines it may lag the frame slightly and snap on drop. Tunable.
- Coordinate sync assumes DPI-unaware 1:1 CSS-px==client-px (as the rest of
  the app does). On a scaled/high-DPI display, mis-placed containers are the
  first thing to check.
- Browsers/UWP/elevated apps may refuse to embed → they open normally (the
  expected fallback), same as part 1.

**Verification:** `embed_manager.py` passes real `py_compile`; the three-layer
name contract was cross-checked (embed_manager calls only `jarvis.openAppWidget`
/`appWidgetLive`/`closeAppWidget`/`setInfo`, all defined in shell.html; ui.py's
`on_embed_*` JsApi methods match the page's `api.on_embed_*` calls; all four
`release_all`/`start_embed` sites were confirmed in ui.py via Grep). Larger files hit
the §0.5 truncation bug in-sandbox again → verified by authoritative Read/Grep,
not compile. NOT run on real hardware. **Test order on your machine:** open ONE
app first, confirm it embeds and drags; then open a second and confirm both
track; then QUIT FROM THE TRAY and confirm your apps survive (they should pop
back to normal windows) — verify that release-on-quit before trusting it with
apps holding unsaved work.

### -2.6 First real-hardware run: kiosk fixes + video/map/camera (2026-07-11)

Jarvis ran on the real machine for the first time. Two bugs surfaced, both
from the kiosk conflict, plus three blueprint blocks were added.

**Bug fixes (from the live run):**
- "open youtube" showed only the raw URL text and the browser was hidden
  behind the fullscreen kiosk. Fixes: `open_url` now delegates to
  `show_website`; the browser fallback calls `dismiss_dashboard()` to step
  aside so the real browser is visible; the ugly raw-URL info panel is gone;
  and YouTube/video now routes to `play_video` (plays inside the dashboard).
- "turn off the dashboard" did nothing — `dismiss_dashboard` only sank Jarvis
  to the back, which in fullscreen kiosk still filled the screen. Now
  `dismiss_dashboard` → `ui.minimize_dashboard()`: restores the taskbar and
  minimizes the window. A `_user_minimized` flag makes `to_background()` (the
  idle timer) skip re-showing it, and `show()` clears the flag + re-hides the
  taskbar when Jarvis is brought back. (Also: the strong model, gemini-3.5-
  flash, is on a 20/req/day free quota that was exhausted → escalation 429s
  and falls back to the fast model. Not a code bug; consider setting
  GEMINI_STRONG_MODEL to flash-lite or accepting the fallback.)

**Block 11 — video inside Jarvis:** `actions.play_video(query_or_url)` turns a
YouTube link/search or plain description into an embeddable player URL
(`/embed/ID` or `/embed?listType=search`) and shows it in the `web` iframe
widget. `show_website` routes youtube* hosts here. Registered + prompted.

**Block 10 — interactive map:** Leaflet added to `shell.html` (CDN) with a
`livemap` widget, dark CartoDB tiles, `jarvis.setLiveMap(lat,lng,zoom,markers,
title)` bridge, `_leafletMap` lifecycle (rebuilt on open, removed on close).
`ui.set_live_map` / `dashboard_bridge.push_live_map`. `open_map` now geocodes
(reusing `mapview.geocode`) and shows the live pan/zoom map, falling back to
the old static PNG if geocoding fails.

**Blocks 12 + 15 — on-demand camera HUD + hand cursor:** `camera_feed.py`
(new) streams the webcam into a dashboard tile ONLY when asked. Reuses
`gesture.py`'s camera opener + MediaPipe model. Draws the hand skeleton + a
reticle on the index fingertip (Block 15) and applies an edge vignette; frames
are downscaled, JPEG'd, and pushed as data URLs (`jarvis.setCameraFrame`) at
~12fps. Tools: `open_camera` (plain feed), `control_cursor_with_hand` (feed +
point-to-move / pinch-to-click cursor control), `close_camera`. `shell.html`
`camera` widget (img + CSS vignette); `ui`/`dashboard_bridge` camera methods.
Privacy: on-demand only, released on close, nothing to disk — matches the rest
of the vision code.

**Verification:** `camera_feed.py` passes real `py_compile`; the three-layer
bridge contract cross-checked (camera_feed→dashboard_bridge→ui→shell.html; all
names matched via Grep on the authoritative files, since the sandbox still
truncates the larger edited files per §0.5). NOT run on real hardware beyond
the one session above. New deps for the camera feed: `opencv-python` (feed),
plus `mediapipe`+`pyautogui` for the hand cursor (same as gesture control).
Performance unknown: per-frame base64 over the pywebview bridge — if laggy,
lower `_TARGET_FPS`/`_STREAM_WIDTH` in camera_feed.py.

### -2.7 Gemini "blocks 18-41" reconciliation + built 18/20/32/35 (2026-07-11)

The user pasted a 24-block blueprint (18-41). Built the highest-value, safe,
zero-new-dependency ones; reconciled the rest (below) rather than blind-
building 24 modules.

**Built this pass:**
- **Block 18 -- `router.py` (local tier):** `try_local(prompt)` answers trivial
  intents (time, date, system diagnostics) with NO API call, short-circuiting
  `gemini_client.ask()`. Deliberately conservative regex matching. Directly
  eases the free-tier quota the live run hit. NOTE tiers 2/3 of the blueprint
  (fast model / deep-model escalation) already existed as `_ask_fast` +
  `_looks_hard`.
- **Block 20 -- `task_store.py` + persistent `reminders.py`:** reminders now
  persist to `jarvis_tasks.db` (SQLite) and `reload_pending()` reschedules them
  at startup (fired in `main.py`), so they survive restart/crash/sleep.
  Scheduling stays threading.Timer (no APScheduler dep); IDs are the durable DB
  ids. Overdue-while-off reminders fire shortly after boot.
- **Block 32 -- `power_mgr.py`:** `lock_pc`/`sleep_pc` (immediate),
  `shutdown_pc`/`restart_pc` (voice.confirm-gated, 8s grace), `cancel_shutdown`.
  ctypes + `shutdown` command, no new deps.
- **Block 35 -- `clipboard_tools.py`:** `get_clipboard`/`set_clipboard` via
  win32clipboard (pywin32, already a dep) -- read copied text, transform, put
  it back.
All registered in `gemini_client.py` + prompt; all pass real `py_compile`.

**Verdict on the rest (NOT built; reasons):**
- **Already exist / partial:** 33 critic-loop is new but adds an API call per
  reply (quota cost); 37 hardware diagnostics overlaps `sysinfo.py` (has live
  CPU/RAM/disk/battery ticker) -- only GPU temp via gputil would be new.
- **Big deps / deliberate v1 decisions reversed (flagged, need a yes):** 19
  full bento frontend REBUILD (would throw away the working `shell.html` +
  bridge -- reskin regression, skipped like the earlier bento suggestion); 30
  ChromaDB/Faiss RAG (v1 explicitly chose keyword memory to stay light -- big
  dep); 36 Playwright browser operator (heavy; browser automation was
  deliberately scoped out); 40 spatial audio + 41 physics sandbox (niche, low
  assistant value).
- **Genuinely useful, safe, buildable next (need new pip installs, so held for
  a yes):** 25 yt-dlp downloader, 27 psutil process-killer, 28 GitPython
  auto-commit, 29 fernet credential vault, 34 pynput global hotkey, 22
  storage-sanitation scan (no dep, safe -- good quick next), 24 watchdog
  file-watcher, 31 PyPDF2/docx ingestor, 39 daily-standup (compose from
  calendar+email+diagnostics, then schedule), 26 ffmpeg transcoder, 38 network
  watch, 23 workspace launcher, 21 code sandbox, 32 power (done).

**Recommended next batch if the user wants more:** 39 daily standup (high
value, uses existing calendar/email/diagnostics), 22 storage sanitation
(no dep), 27 process killer + 34 global hotkey (small, high utility). The heavy
ones (19/30/36) should each be an explicit decision, not a default.

## -1. 2026-07-10: Shell frontend integration + log-verified bug fixes

The "# JARVIS Project Analysis/Jarvis_ui/JARVIS Shell.dc.html" design
mockup is now the real v1 frontend. What changed in `jarvis/` (v1 only —
jarvis-v2/v3 untouched):

- **`shell.html` (new)** — the Shell design (ambient clock / core ring /
  dashboard modes, flying ring, ticker, news, chart, conversation log with
  typed input, floating draggable/resizable widgets, dock) ported from the
  React/DC mockup to dependency-free vanilla HTML/CSS/JS. Opens standalone
  in a browser (demo echo mode) for design review. Exposes the exact
  `window.jarvis.*` bridge the mockup documented, plus v1-backend
  extensions: `setAssignments`, `setInfo`, `setMap`, `showEmbed`/
  `embedSucceeded`/`hideEmbed`, `wake`.
- **`ui.py` (rewritten)** — loads `shell.html` via pywebview instead of an
  inline-HTML f-string. Same public surface as before (main.py/
  dashboard_bridge.py unchanged in what they call), plus
  `set_command_handler()` / `push_reply()` for the typed input. JS calls
  are queued behind the page's `loaded` event (early startup calls were
  previously droppable). Window is opaque `#050a14` per the design — the
  fragile `transparent`/`vibrancy` experiment is gone.
- **`main.py`** — typed "ask jarvis…" commands now run the same
  gemini_client.ask() → tools → spoken-reply pipeline as voice, serialized
  by a lock, without auto-hiding the window afterward.
- **Bug fixes (all log-verified from today's jarvis.log):**
  1. `voice.listen_raw()` — a network blip in `recognize_google()` raised a
     raw URLError that killed the whole `jarvis_loop` thread (19:18 crash):
     Jarvis went permanently deaf until restart. Now treated as silence.
  2. `config.py` — `GEMINI_STRONG_MODEL` defaulted to `gemini-3.1-pro`,
     which does not exist (404 on every escalated question; the strong-model
     feature had never worked). Default is now `gemini-3.5-flash` (stable,
     per ai.google.dev/gemini-api/docs/models as of 2026-07-09).
  3. `gemini_client.py` — a 404 from the strong model now disables
     escalation for the rest of the process instead of paying a doomed
     round-trip on every hard question; `ask()` is also lock-serialized now
     that voice and typed input can call it concurrently.
  4. `voice.py` — `pygame.mixer.init()` no longer crashes the app at import
     on a machine with no audio output device.
- **Not yet run on real hardware.** No Python/pywebview available in the
  session that wrote this. Before first run: `pip install pywebview` into
  the interpreter that actually runs Jarvis — today's log shows that's the
  SYSTEM Python 3.12 (`AppData\Local\Programs\Python\Python312`), not the
  project venv, even though start_jarvis.vbs points at the venv. Worth
  reconciling (either install everything into the venv and use it, or
  accept system Python) — the split is a footgun.
- Known cosmetic gap: the dashboard's ticker/chart are static demo data;
  news headlines only fill in when get_news pushes text (as an info widget,
  not the dash news list yet). Wiring `jarvis.setNews`/`setTicker` to
  news.py/stocks.py output is the natural next pass.

### -1.1 Same day, later: "combined Jarvis" capability pass

Features inventoried from instagram.com/huwprosser and
instagram.com/maninalabs (reels reviewed frame-by-frame via muted seek +
screenshots; maninalabs' own jarvis.driftworksstudios.com capability list
used as his official feature spec), then implemented for v1:

- `vision_tools.py` — look_at_screen: screenshot -> Gemini vision Q&A
  (screenshot only on request, never in the background).
- `webtools.py` — read_webpage, search_web (DuckDuckGo html), and
  research_topic (search -> read 3 sources -> strong-model brief with
  cited sources, pushed to the dashboard).
- `deep_research.py` — start/status/stop background research: an
  agenda-driven loop (search -> read -> extract findings -> follow-up
  questions) paced across up to 12 hours (~2 calls/round, <=60 rounds, so
  a full run stays a small fraction of the free-tier daily quota), final
  strong-model report spoken + shown + saved to research_reports/*.md +
  top takeaways written into persistent memory.
- `sysinfo.py` — get_system_diagnostics tool + a live-ticker thread that
  replaces the shell's demo market ticker with real CPU/RAM/disk/battery/
  uptime (ctypes/shutil/typeperf, no new deps).
- `reminders.py` — set/list/cancel_reminder (in-memory Timers; not
  restart-persistent, stated in the tool docstring).
- `gesture.py` — webcam hand control ported from jarvis-v3's Tasks-API
  MediaPipe module: cursor, pinch click, held-pinch grab-and-drag,
  two-finger scroll. Off by default; start/stop tools; needs
  `pip install mediapipe opencv-python pyautogui` (added to
  requirements.txt as optional). Never run against a live webcam yet.
- `actions.py` — media_control (system media keys), search_files
  (read-only name search under the home folder).
- `shell.html` — the ring now glides to the corner (0.9s bezier) whenever
  content takes the screen (widgets/embed/dash) and returns when clear;
  map/info widgets open centered and large.
- System prompt — new intelligence doctrine (finish the whole job in one
  turn, research instead of refusing, take evidence-backed positions) and
  a rewritten access charter per the user's explicit direction: FULL
  computer access used freely, confirmation reserved for critical/
  irreversible actions only, plus three hard lines (no self-modification,
  full transparency on request, "stop" halts everything). Escalation
  keywords extended to research/critical-thinking asks.

Verified by manual review + import-graph check only (no Python available
in this session — sandbox VM failed to start). Run `python main.py` and
report errors.

Everything below this section predates this pass.

Previous update: 2026-07-09 (v3 "OS companion" migration pass, part 2)
Current version: v2 unreleased (0.3.0 backend, unversioned frontend).
Git is now initialized with one commit (Milestone 1 scaffold) — see §0.4;
everything since, including both the local-first and OS-companion
migrations, is uncommitted working tree changes, not yet a second commit.

## 0. Architecture decision (2026-07-09)

Decision: **full rewrite** to the target architecture below. The Python/
Tkinter/Gemini app (documented in full in the Appendix) is the **legacy v1
implementation**. It keeps running unmodified — nothing was deleted or
broken as part of the rewrite — but v2 (`jarvis-v2/`) is a genuinely new
codebase, not an incremental extension of v1's stack. v1's working logic
(tool definitions, OAuth flow, prompt/system-instruction design, dashboard
visual language) was the reference implementation ported over, not code
kept running long-term.

**Target architecture (v2):**
- Frontend: React + TypeScript, Tauri shell, TailwindCSS, Framer Motion, Three.js
- Backend: Python, FastAPI, async
- Storage: SQLite (+ a partial vector-memory groundwork — see §0.2, M10)
- AI: modular local-first provider interface (Ollama default, LM Studio
  alternate, Claude/Gemini optional cloud fallbacks — see M7 and §0.6, the
  2026-07-09 local-first migration)
- Design: plugin architecture, event-driven, modular

### 0.1 Workflow note

The master prompt specified stopping for approval after each milestone.
You explicitly overrode that on 2026-07-09 ("Lets move on and review your
work yourself and dont stop until all the milestones are achieved") — so
milestones 2 through 20 below were built back-to-back with self-review
(compile checks, byte-level file verification, manual read-throughs)
standing in for your approval at each step, per that instruction.

### 0.2 Milestone status — v2

| # | Milestone | Status | Notes |
|---|---|---|---|
| 1 | Project architecture & scaffolding | Done, except git (see §0.4) | Tauri+React+TS+Tailwind frontend skeleton, FastAPI backend skeleton |
| 2 | Backend core (FastAPI, async, config, logging, SQLite) | Done | `app/config.py`, `app/logging_config.py`, `app/db.py` |
| 3 | Frontend shell (Tauri + React + TS + Tailwind, connects to backend) | Done (untested build) | Scaffolded in M1; never actually compiled/run — no Rust/Node toolchain in this sandbox. See §0.3. |
| 4 | Dashboard UI (React port of the HUD design) | Done | `HudHeader`, `RadarCore`, `CalendarPanel`, `MailPanel`, `TranscriptBar`, `ParticleField` |
| 5 | Animations (Framer Motion transitions, Three.js AI core) | Done | Boot-in transitions via Framer Motion; particle field via Three.js in `ParticleField.tsx` |
| 6 | Voice system (STT/TTS, wake word) | Done, turn-based not streaming | `routers/voice.py` WebSocket. STT is now faster-whisper (offline); TTS is now Kokoro/Piper (offline) — migrated 2026-07-09, see §0.6. Wake word still reuses the same offline transcription in a short-timeout loop rather than a dedicated wake-word engine. |
| 7 | AI provider system (local-first: Ollama/LM Studio, optional Claude/Gemini) | Done, no local server reachable from this sandbox to verify against | `get_provider()` is now async and defaults to Ollama; Claude/Gemini only activate if explicitly selected in Settings AND their key is configured. See §0.6 for the full migration writeup. |
| 8 | Desktop control tools | Done | Ports v1 `actions.py` + adds mouse/keyboard/clipboard/window control (pyautogui/pyperclip/pygetwindow) |
| 9 | AI planner/agent loop | Done (folded into M7) | Manual multi-round tool-calling loop shared by both providers against one `ToolSpec` registry — no separate "planner" module, the loop itself is the agent |
| 10 | Memory (SQLite + retrieval) | Done, real semantic search as of 2026-07-09 | Conversation log + preferences + routines are real SQLite tables. `search_facts()` now does real local cosine-similarity search over sentence-transformers embeddings (all-MiniLM-L6-v2) instead of a keyword `LIKE` query — see §0.6. Facts added before the migration have no embedding and won't surface in semantic search (non-issue on a fresh install). |
| 11 | Calendar + Gmail integration | Done, unverified live | Direct port of v1's OAuth/API logic, wrapped in `asyncio.to_thread()`. Same `credentials.json` setup as v1 required before first use. |
| 12 | Vision (webcam, screen OCR, face/QR detection) | Done, unverified against hardware | `app/tools/vision.py` — pytesseract OCR needs the separate Tesseract-OCR binary installed on Windows, not just the pip package |
| 13 | Gesture control (MediaPipe + OpenCV) | Done, unverified against hardware | Background-thread service, architecturally different from every other (stateless) tool — never run against a live webcam |
| 14 | Automation routines | Done | `app/plugins/automation.py` — named routines stored via the same preferences/routines tables as M10 |
| 15 | Browser automation | Done, scoped down | Read/summarize a webpage's text only (httpx + BeautifulSoup) — no form-filling, tabs, or persistent browser session; documented as a deliberate scope cut |
| 16 | Plugin system | Done | `app/plugin_loader.py` + `app/tools/registry.py` — a plugin is any module in `app/plugins/` with a `register_all()` |
| 17 | Settings UI | Done | `app/routers/settings.py` (GET/POST over the M10 preferences table) + `SettingsPanel.tsx`, opened via the gear icon in `HudHeader` |
| 18 | Performance optimization | Done (scoped) | Provider instances are cached (singleton per process, not rebuilt per request); SQLite now runs in WAL mode + a busy timeout so concurrent reads/writes from voice/chat/calendar-mail don't lock each other out. Connection pooling (every `memory.py` call still opens/closes its own aiosqlite connection) was consciously left as a future step rather than a rushed refactor. |
| 19 | Security & privacy hardening | Done (scoped) | `ToolSpec.destructive` flag added; `run_command`, `write_file`, `close_window`, `delete_email`, `delete_calendar_event` now hard-refuse to execute unless called with `confirmed=true` — the model has to be told "yes" was given before it can act, not just be asked nicely to check first. A real UI-side confirm-and-resubmit round trip (prompt shown in the Tauri window itself) is still not built — this is a backend-level gate, not a UX flow, and is the one piece of v1's `voice.confirm()` behavior not yet ported 1:1. |
| 20 | Final polish, testing, packaging/installer | Partial, honestly | Every `.py` file compiles and has been byte-verified (see §0.5); every `.tsx`/`.ts` file has been byte-verified but never actually built (`npm install` timed out in this sandbox — see §0.3). No installer/packaging was attempted; `src-tauri/tauri.conf.json` still has an empty bundle icon array, flagged since M1, which blocks a real Tauri build until real icons are added. Backend `pip install` is now a heavier, multi-GB PyTorch-based install (Kokoro, sentence-transformers, faster-whisper, MediaPipe) — budget real time/disk for it, see §0.6. |

### 0.3 What genuinely cannot be verified from this sandbox

- The frontend has never been built or run (`npm install` hung/timed out
  here; no Rust toolchain either). Everything was verified by reading full
  file contents and checking for syntax/structural correctness, not by
  compiling or rendering it. **You should run `npm install` inside
  `jarvis-v2/frontend` yourself and report any errors** before trusting the
  UI renders as designed.
- Gesture control (M13) and vision (M12) were written against MediaPipe's
  documented API and OpenCV's standard patterns but never run against a
  real webcam.
- Neither AI provider (M7) has been exercised against a live API key from
  this sandbox — no network path to Anthropic/Google from here for that.
- Packaging a real Tauri `.exe` installer (M20) needs your local Rust +
  MSVC Build Tools + Node — not achievable from this environment at all.

### 0.4 Outstanding action item: git

Still not confirmed. Milestone 1 asked you to run, in PowerShell inside
`jarvis-v2/`:

    git init
    git add -A
    git commit -m "Milestone 1: project architecture scaffold"

because the sandbox hit a filesystem permission wall trying to do this
itself (see §0.5 for the related, now-understood bug). If you haven't run
that yet, the entire v2 tree — all 20 milestones — currently has no commit
history at all. Worth doing before anything else, ideally with a second
commit capturing everything built since M1 too.

### 0.5 Sandbox filesystem desync bug (discovered + fixed during this session)

While self-verifying the backend with `python3 -m py_compile`, one file
(`app/memory.py`) threw a syntax error that the Read tool's view of the
same file did not show — the file editor and the shell were seeing two
different versions of the same path. Investigating further found this
wasn't isolated: `app/main.py`, `frontend/src/App.tsx`, `.gitignore`, and
`backend/requirements.txt` were all silently truncated in the
shell-visible copy, in a way that happened to still be syntactically valid
in most cases (so a naive compile check wouldn't have caught it) rather
than throwing an obvious error. All affected files were rewritten directly
through the shell (not the file editor) and re-verified byte-for-byte
against the correct content; a null-byte scan and a full recompile across
every backend `.py` file and frontend `.ts`/`.tsx` file came back clean
afterward. Noting this here because it's a real risk for any future work
on this project from a similar sandboxed environment — if a file looks
shorter than expected or a compile error points at oddly truncated code,
suspect this bug first and verify by rewriting the file directly rather
than trusting either tool's view in isolation.

### 0.6 Local-first migration (2026-07-09)

You asked for a migration — not a rewrite — from a cloud-assisted assistant
into a local-first one: internet optional, cloud providers reduced to
opt-in plugins, everything else on the existing architecture preserved.
That's what this section documents. Nothing in §0.2 above was deleted or
replaced wholesale; the dashboard, HUD, Tauri/FastAPI/SQLite skeleton,
tool registry, plugin system, and every M8–M17 tool module are unchanged
in shape, only the AI/voice/memory internals were swapped for local
equivalents.

**Migration report (what changed, file by file):**

- `app/config.py` — added local-provider settings (Ollama/LM Studio base
  URLs and models, Whisper model size/device/compute type, TTS
  engine/voice, Piper model path), all with working local defaults so an
  empty `.env` still runs.
- `app/providers/local_common.py` (new) — a shared OpenAI-tool-calling-
  compatible request loop, since Ollama's `/v1` endpoint and LM Studio's
  native API speak the same wire format. Avoids duplicating the tool-loop
  logic a third and fourth time alongside Claude's and Gemini's.
- `app/providers/ollama_provider.py`, `app/providers/lmstudio_provider.py`
  (new) — the two local providers, plus `list_installed_models()` /
  `list_loaded_models()` so Settings can show what's actually available
  rather than a guess.
- `app/providers/__init__.py` — `get_provider()` is now **async** (it reads
  the `ai_provider` preference from SQLite) and defaults to Ollama.
  Claude/Gemini only construct if explicitly chosen AND their key exists;
  otherwise it logs a warning and silently falls back to Ollama rather
  than erroring. Providers are now cached per-name so switching providers
  in Settings takes effect on the next request, not just at process start.
  `app/routers/chat.py` was updated for the two call sites that needed
  `await`.
- `app/providers/system_prompt.py` — added the requested voice personality
  (calm, concise, professional, British English) and an explicit mention
  of the M19 confirm-gate mechanism so every provider's model actually
  knows the hard gate exists, not just the soft "please ask first" framing
  that existed before.
- `app/routers/voice.py` — STT swapped from `SpeechRecognition`'s
  `recognize_google()` (a cloud call) to faster-whisper running fully
  offline; mic *capture* still uses `sr.Microphone()` (that's local, no
  network involved) — only the transcription backend changed. TTS swapped
  from `pyttsx3` (Windows SAPI, robotic) to Kokoro (primary) with Piper as
  a configurable lighter-weight fallback, played back via `winsound`
  (stdlib, matches the app's existing Windows-only tooling). The WebSocket
  contract (`listen` / `wait_for_wake_word` / `speak`) didn't change, so
  the frontend needed zero changes for this swap.
- `app/memory.py` — `search_facts()` now does real cosine-similarity
  nearest-neighbor search over sentence-transformers embeddings
  (`all-MiniLM-L6-v2`, 384-dim, computed on-device) instead of a keyword
  `LIKE` query. `add_fact()` computes and stores the embedding at write
  time. Falls back to the old keyword search if the embedding model can't
  load, so this degrades instead of breaking.
- `app/tools/desktop.py` — added local power controls (`lock_pc`,
  `sleep_pc` non-destructive; `shutdown_pc`, `restart_pc` destructive and
  hard-gated), a local desktop notification tool (`show_notification`, via
  `plyer` — no cloud push service), and permanent file/folder deletion
  (`delete_path`, destructive and hard-gated, explicitly distinguished from
  a recycle-bin move in its own description so the model doesn't undersell
  how irreversible it is).
- `app/routers/settings.py` + `SettingsPanel.tsx` — provider dropdown now
  offers Ollama/LM Studio/Gemini/Claude (was Gemini/Claude only), with a
  live Ollama-model dropdown fetched from `GET /settings/models/ollama`,
  plus TTS engine/voice fields. Changing a provider-relevant setting now
  calls `reset_provider_cache()` so it takes effect immediately.
- `frontend/src/components/RadarCore.tsx` + `index.css` — added a one-shot
  "sonar ping" boot animation fired on activation (ported from the original
  `jarvis_hud_dashboard.html` prototype's `.boot-ping`), covering the
  requested startup-animation goal. The waveform bars already varied by
  voice-pipeline state (listening/thinking/speaking) before this migration
  — see the honesty note in that file's comments about what "voice-
  reactive" does and doesn't mean here (state-driven, not literally live
  microphone/speaker amplitude — true audio-reactive visualization would
  need raw audio streamed to the browser, flagged as a real follow-up).
- `requirements.txt`, `.env.example`, both `README.md` files — updated for
  the new local-model setup flow (install Ollama, pull a model, first-run
  downloads for Whisper/Kokoro).

**API verification methodology:** faster-whisper, Kokoro, and Piper all
changed their public APIs across recent versions, so rather than writing
against half-remembered signatures, this sandbox actually `pip install`ed
each package and read the installed source (`transcribe()`'s real
signature, `KPipeline.__call__`/`Result.audio`, `PiperVoice.load`/
`synthesize_wav`) before writing the integration code in `voice.py`. This
is a meaningfully higher bar than the "written against documented shape,
not executed" caveat that applies to the Claude/Gemini/Ollama/LM Studio
providers, which couldn't be checked the same way (no reachable server for
any of them from this sandbox).

**Architecture review:** the provider abstraction (`AIProvider`, one
`ask()`/`reset()` interface, one shared `ToolSpec` registry) held up well
under this migration — adding two new providers required zero changes to
any tool module and only an `await` fix at the two call sites in
`chat.py`. The tool registry, plugin loader, and destructive-gate pattern
from M16/M19 also needed no changes to accommodate six new tools. The one
real architectural cost of "local-first by default" is that `get_provider()`
became async, which is a breaking change for any future caller that isn't
already inside an async context — worth remembering if a synchronous
caller (e.g. a background thread) ever needs a provider.

**Performance review:** local inference trades cost (free) for latency
(a 7-8B model on a 6GB laptop GPU will be noticeably slower per token than
a cloud API, and STT/TTS now run local models instead of a network round-
trip). Provider and embedding-model instances are cached per-process
(loaded once, not per-request) specifically to keep this manageable — the
expensive part is model load time, not inference once warm. Whisper/Kokoro
model downloads happen lazily on first use rather than at startup, so the
backend still starts instantly even before those models are fetched; the
tradeoff is the *first* voice interaction after a fresh install will be
slow while it downloads. GPU contention between the LLM (Ollama) and any
GPU-accelerated STT/vision work at the same time was not load-tested here
(no GPU in this sandbox) — worth watching on real hardware if you use
voice and vision simultaneously.

**Security review:** no telemetry, analytics, or cloud logging exists
anywhere in this codebase — there was none before this migration either,
so there was nothing to remove. Local-first meaningfully *reduces* the
attack/privacy surface versus the prior default (Gemini/Claude got every
message; Ollama/LM Studio get none by default now). The M19 confirm-gate
now covers all destructive local-system tools including the three added
in this migration (`shutdown_pc`, `restart_pc`, `delete_path`). Two gaps
worth naming honestly: (1) `run_command` still executes arbitrary shell
commands once confirmed — the gate stops silent execution, not a
determined "yes" from a user who doesn't realize what they agreed to; (2)
Ollama/LM Studio's local HTTP servers have no auth by default — fine on a
single-user PC, but if either is ever exposed on a network interface
instead of localhost, anything on that network could talk to it. Neither
of these is new to this migration, but both are more relevant now that the
default provider is a local server rather than an authenticated cloud API.

**Code quality review:** the local providers reuse `_OpenAICompatProvider`
rather than duplicating Claude/Gemini's tool-loop pattern a third and
fourth time — the one piece of intentional refactoring in this pass.
Everything else was additive (new files, new functions appended to
existing modules) specifically to honor "don't refactor for style, only
where it measurably helps" — desktop.py, memory.py, and the provider
package all kept their existing structure and docstring conventions rather
than being reorganized.

**Remaining technical debt (honest list):**
- Wake-word detection still repurposes full Whisper transcription in a
  loop instead of a lightweight dedicated wake-word model — works, fully
  offline, but heavier than necessary per wake attempt.
- No real UI-side confirm-and-resubmit flow for destructive tools still
  (the M19 gap) — the model has to remember to ask, then pass
  `confirmed=true`; a proper prompt-in-the-Tauri-window flow would remove
  that reliance on the model behaving correctly.
- `memory.py` still opens a fresh SQLite connection per call rather than
  pooling (flagged in M18, unchanged by this migration).
- No backfill path for pre-migration `memory_facts` rows without
  embeddings (moot on a fresh v2 install, real if this ever runs against
  older data).
- True streaming STT/TTS (partial transcripts while speaking, audio that
  starts before the whole sentence is synthesized) is still not
  implemented — turn-based, as documented since M6.
- None of the local-model integrations (Ollama, LM Studio, faster-whisper,
  Kokoro, Piper, sentence-transformers) have been run end-to-end on real
  hardware from this sandbox. Verify each one on your PC and report back
  anything that doesn't match the documented API this was written against.

**Recommended future roadmap (not started, in rough priority order):**
1. Verify the full local stack on your actual hardware (Ollama reachable,
   a real voice round-trip, a real chat round-trip) and fix whatever
   doesn't match.
2. Build the real UI-side confirmation flow for destructive tools (closes
   the M19 gap properly instead of relying on the model's cooperation).
3. Replace the Whisper-based wake-word loop with a dedicated lightweight
   wake-word model (openWakeWord or Porcupine) for lower latency/CPU use.
4. True streaming STT/TTS for a more natural conversational feel.
5. SQLite connection pooling in memory.py if usage ever gets concurrent
   enough for it to matter.
6. Embedding backfill utility for any pre-migration fact data, if needed.

**Milestone roadmap (v2) — kept for reference, see §0.2 for actual status:**

| # | Milestone |
|---|---|
| 1 | Project architecture & scaffolding |
| 2 | Backend core (FastAPI, async, config, logging, SQLite) |
| 3 | Frontend shell (Tauri + React + TS + Tailwind, connects to backend) |
| 4 | Dashboard UI (React port of the HUD design already prototyped in `jarvis_hud_dashboard.html`) |
| 5 | Animations (Framer Motion transitions, Three.js AI core) |
| 6 | Voice system (streaming STT/TTS, wake word, interruptible speech) |
| 7 | AI provider system (modular Claude/Gemini backend, ports v1's tool-calling design) |
| 8 | Desktop control tools (apps, windows, mouse/keyboard, clipboard) |
| 9 | AI planner/agent (multi-step planning, tool use, error recovery) |
| 10 | Memory (SQLite + vector store, semantic retrieval, preferences/routines) |
| 11 | Calendar + Gmail integration (ports v1's google_services.py) |
| 12 | Vision (webcam, screen capture, OCR, object/face detection) |
| 13 | Gesture control (MediaPipe + OpenCV) |
| 14 | Automation routines (Study Mode, Gaming Mode, etc.) |
| 15 | Browser automation |
| 16 | Plugin system |
| 17 | Settings UI |
| 18 | Performance optimization |
| 19 | Security & privacy hardening |
| 20 | Final polish, testing, packaging/installer |

---

### 0.7 v3 "OS companion" migration (2026-07-09, part 2)

You asked for a second, larger shift: not "a desktop app with voice" but
"a living AI operating-system companion" — always running, always listening
for the wake word, full-duplex conversation with barge-in, a system tray
presence with launch-at-startup, a true transparent overlay HUD instead of
an opaque app window, deeper desktop/gesture integration, a lightweight
knowledge graph, long-term goals, and a background reflection engine that
improves memory organization without ever retraining the model. This
section documents what changed, file by file, and — as with §0.6 — is
honest about what was verified by execution versus verified by reading
official docs/source, since this sandbox has no microphone, no speakers,
no GPU, and (newly relevant this pass) no Rust toolchain either.

**Migration report (what changed, file by file):**

- `app/voice_io.py` (new) — STT (faster-whisper + the anti-hallucination
  defenses added earlier this session) and TTS (Kokoro/Piper, now exposed
  as a *streaming* generator of audio chunks) extracted out of
  `routers/voice.py` so both the new always-on engine and the old
  turn-based WebSocket actions can share one implementation.
- `app/voice_engine.py` (new) — the actual always-on loop: one continuous
  `sounddevice.InputStream`, openWakeWord running continuously while idle,
  an energy-based VAD that auto-detects end of speech (no fixed timeout),
  streaming LLM calls pipelined into streaming TTS (sentence N is spoken
  while sentence N+1 is still generating), and a barge-in monitor that
  cancels both playback and the in-flight LLM stream the moment sustained
  speech is detected while Jarvis is talking. Broadcasts state/transcript
  events to any number of subscribers rather than being driven by one
  WebSocket connection.
- `app/routers/voice.py` (rewritten) — no longer owns the loop; now a thin
  relay between `voice_engine`'s broadcast queue and connected WebSocket
  clients, plus a small set of manual actions (`activate`, `sleep`,
  `speak`, and the legacy one-shot `listen`) for a push-to-talk-style
  fallback UI.
- `app/providers/base.py` + `app/providers/local_common.py` — added
  `ask_streaming()`, real incremental token streaming for Ollama/LM Studio
  (default no-op single-chunk wrapper for Claude/Gemini, not touched this
  pass). Tool-calling rounds still fully accumulate before executing; only
  the final natural-language round streams, which is also the only round
  where streaming actually helps perceived latency.
- `app/config.py` — new settings for wake word name/threshold, VAD speech
  RMS/silence timeout/max utterance length, barge-in enable/threshold/
  sustain time, and reflection engine enable/interval. All heuristic
  thresholds, all real tuning knobs, not decorative.
- `app/routers/settings.py` + `SettingsPanel.tsx` — "Always Listening" and
  "Barge-in" toggles (preferences-table-backed, override the `.env`
  default, take effect on next backend restart), gesture calibration
  sliders (pinch sensitivity, cursor smoothing), and a live `/diagnostics`
  status readout (voice engine state, wake-word/mic load status, Ollama
  reachability) shown right in the panel.
- `app/tools/desktop.py` — added `get_monitors`, `snap_window` (left/right/
  top/bottom/maximize/center, multi-monitor aware via `screeninfo`),
  `scroll_mouse`, `drag_mouse`.
- `app/tools/gesture.py` — pinch is now `mouseDown`/`mouseUp`-bracketed
  instead of a single `click()`, so a held pinch while moving is a real
  drag, not just a click; added a two-finger (index+middle extended,
  ring+pinky curled) vertical-movement scroll gesture; added exponential
  cursor smoothing; pinch threshold and smoothing now read from the
  preferences table (calibration) instead of being hardcoded constants.
- `app/memory.py` + `app/db.py` — three new tables: `entities` and
  `entity_relationships` (a lightweight knowledge graph — plain SQLite
  rows and joins, deliberately not a dedicated graph database, see the
  honesty note in `memory.py`'s module docstring for why) and `goals`.
- `app/tools/knowledge.py` (new) — exposes the graph/goals tables as
  AI-callable tools: `remember_relationship`, `recall_relationships`,
  `remember_goal`, `get_goals`, `finish_goal`.
- `app/reflection.py` (new) — a background task that periodically
  summarizes recent conversation history into new memory facts via a
  throwaway Ollama call (never the live conversation's own provider
  instance, to avoid polluting its history — see that file's module
  docstring for the full reasoning). Never touches model weights.
- `app/routers/diagnostics.py` (new) — `GET /diagnostics`: voice engine
  state, whether the wake-word model/mic actually loaded, Ollama
  reachability, active provider, registered tool count, DB status. Read-
  only, no secrets exposed.
- `app/providers/system_prompt.py` — added an explicit identity/mission
  statement (help accomplish goals, reduce repetitive work, protect
  privacy, never fabricate, never be intrusive) and made the model aware
  of the new goals/knowledge-graph tools and that it may be reached by
  voice (shorter sentences, avoid anything awkward read aloud).
- `frontend/src/hooks/useVoice.ts` (rewritten) — no longer imperatively
  drives listen()/speak() in a loop; opens one WebSocket and forwards
  whatever the backend broadcasts to a caller-supplied handler. Still has
  the single-flight `connectingRef` fix from earlier this session, plus a
  new auto-reconnect (backend now owns the loop independently of any one
  connection, so a dropped socket shouldn't strand the HUD).
- `frontend/src/App.tsx` (rewritten) — the entire wake-word→session→sleep
  `while(true)` loop (and the StrictMode double-invoke bug that used to
  live in it, see earlier this session) is **gone**. App.tsx is now a
  passive event handler that updates HUD state from backend broadcasts.
  Also wires window click-through (transparent + invisible when idle,
  interactive when active, via Tauri's `setIgnoreCursorEvents`) and a
  drag region on the header title for moving the now-titlebar-less window.
- `frontend/src/hooks/useJarvisState.ts` — `setTranscript(you, reply)`
  split into `setYouSaid`/`setReply`/`appendReply` to support streamed
  partial replies arriving sentence by sentence instead of all at once.
- `frontend/src/components/HudHeader.tsx` / `RadarCore.tsx` — added a
  manual "talk to Jarvis" mic button (push-to-talk fallback, skips the
  wake word) and made the radar core itself clickable for the same
  purpose; added the `data-tauri-drag-region` window-drag handle.
- `frontend/src-tauri/` — added a system tray (Show / Hide / Quit) via
  `tauri::tray::TrayIconBuilder`, `tauri-plugin-autostart` for launch-at-
  Windows-startup (off by default, toggled from Settings), and automatic
  backend process spawning (`std::process::Command` running the venv's
  `python -m app.main`, killed on Quit) so the user runs one app, not a
  Tauri window plus a separate backend terminal. `tauri.conf.json` gained
  `alwaysOnTop`, `skipTaskbar`, and `shadow: false` for a genuine overlay
  feel instead of a bordered app window.
- `App.tsx`'s root background changed from an opaque `bg-jarvis-bg` to
  transparent — this is a real, concrete bug fix, not just polish: the
  Tauri window was already configured `transparent: true` since Milestone
  1, but the React root painted a fully opaque background over the whole
  window anyway, so the "transparent overlay" setting was doing nothing
  visually before this pass.

**API verification methodology:** openWakeWord's `Model`/`predict()`
contract was verified by actually `pip install`ing it in this sandbox and
reading `openwakeword/model.py` and `openwakeword/__init__.py` directly
(confirmed: `hey_jarvis` is a real bundled pretrained model, confirmed the
ONNX backend avoids the Windows-unfriendly `tflite-runtime` dependency,
confirmed the exact frame size/dtype contract). sounddevice's
`InputStream`/`OutputStream` contract was verified against the actual
installed copy already present in this project's real venv (found at
`backend/venv/Lib/site-packages/sounddevice.py`, version 0.5.5 — better
than a fresh sandbox install, since it's literally what your machine has).
The Tauri/Rust tray, autostart, and shell APIs were checked against
Tauri's official v2 documentation fetched live during this session
(v2.tauri.app/learn/system-tray, /plugin/autostart, /plugin/shell) rather
than written from memory. What could NOT be verified: this sandbox has no
Rust/Cargo toolchain at all (confirmed by trying), so none of the
`frontend/src-tauri/` Rust code has been compiled — "matches the official
docs" is a real bar, but not the same guarantee as "builds." Frontend
TypeScript verification was also attempted for real this pass (unlike the
previous migration, where `npm install` reportedly timed out) —
`npm install` actually succeeded against this project's real, pre-existing
`node_modules` (synced from your machine), but both `npx tsc --noEmit` and
`npx vite build` failed with `SyntaxError: Unexpected end of input` inside
their own bundled dependency files (TypeScript's `_tsc.js`, Vite's
internal chunk bundle) — those files are truncated on this specific
sandbox mount in the same way project source files have been before (see
§0.5), confirmed by checking file sizes (`_tsc.js` was 450KB; the real
file is several MB) and confirmed a clean reinstall doesn't fix it
(`EPERM: operation not permitted` blocks the mount from fully rewriting
those files). This is an environment limitation, not a defect introduced
here — every `.tsx`/`.ts` file touched this pass was instead verified by
full manual review plus automated brace/paren-balance and prop-name/
interface-field cross-referencing (grepped every prop passed against every
prop declared, every `updateSetting(key, ...)` call against the `Settings`
interface) — a real, if weaker, substitute for a real compile. **You
should run `npm install && npx tsc --noEmit` yourself on your actual
machine and report any real type errors** — this sandbox's inability to do
that is a first for this project's frontend layer specifically, worth
flagging clearly rather than silently downgrading confidence.

**Architecture review:** moving voice ownership from the frontend
(imperative WebSocket-driven loop) to the backend (autonomous background
task broadcasting to passive subscribers) is the single biggest
architectural change in this project's history so far, bigger than the
local-first migration. It's also, structurally, a strictly safer design:
the entire class of bug that bit this project earlier this session (React
StrictMode double-invoking a loop with fragile cancellation-flag state)
cannot recur, because there is no loop-with-cancellation-state on the
frontend anymore — just stateless event handlers reacting to backend
broadcasts. The cost is that the frontend is now "just a view" for voice
specifically; anything that needs frontend-side voice state (e.g. a visual
waveform driven by literal live audio, still not implemented — see
`RadarCore.tsx`'s existing honesty note, unchanged by this pass) would
need the backend to additionally stream raw audio or amplitude data over
the same WebSocket, which it doesn't yet. The knowledge graph deliberately
reuses the existing SQLite/aiosqlite pattern rather than introducing a
graph database dependency — consistent with this project's established
"local-first, minimal new dependencies" bias, and honestly scoped as
"good enough for one user's data, not a real multi-hop graph engine" in
`memory.py`'s own docstring.

**Performance & latency review (target hardware: Intel i7-13650HX, RTX
4050 Laptop 6GB VRAM, 16GB RAM):**
- The always-on wake-word listener (openWakeWord, ONNX backend, CPU-only)
  is specifically the low-idle-cost piece this migration was built around
  — it replaces the previous approach (running full faster-whisper
  transcription in a 5-second polling loop even while idle), which was
  needlessly using Whisper-scale compute just to detect a wake phrase.
  openWakeWord's own published benchmarks (not independently re-verified
  here, no CPU profiler available in this sandbox) claim roughly 1ms of
  inference per 80ms audio frame on a modern CPU core — i.e., a small
  single-digit percentage of one core, not a GPU or Whisper-sized cost, for
  the idle state. This is the most defensible, evidence-backed performance
  claim in this section; everything else below is architectural reasoning,
  not a benchmark.
- Latency budget for one conversational turn, most-to-least expensive: (1)
  faster-whisper transcription of the captured utterance — runs once VAD
  detects end-of-speech, on `small.en`, should be sub-second on this CPU;
  (2) Ollama's first-token latency on a Q4_K_M 7-8B model on a 6GB GPU —
  the biggest and least predictable cost, easily 0.5-2s depending on
  context length and whether the model is already warm in VRAM; (3) Kokoro
  synthesis of the first sentence — the streaming pipeline (M22) means this
  now overlaps with steps 4+ of the LLM's continued generation instead of
  waiting for the whole reply, which is the actual latency win this pass
  delivers, not a raw speed increase in any one component. None of these
  three numbers were measured on real hardware from this sandbox (no GPU,
  no Ollama server reachable) — they're reasoned estimates based on the
  model/hardware class, not benchmarks, and should be treated as such
  until you report real numbers.
- GPU contention: Ollama (LLM) and any GPU-accelerated component running
  at the same time (Whisper on CUDA if configured, though `small.en` is
  fine on CPU) share the same 6GB budget. This wasn't new to this
  migration but is more likely to actually happen now that voice is
  always-on rather than only active during an explicit session — worth
  watching if you also use vision/gesture (both CPU/webcam-bound, not
  GPU-heavy, so lower risk) at the same time as a long voice conversation.
- Idle resource use, specifically: with the mic stream open continuously
  (required for "always listening"), CPU cost while fully idle is now the
  wake-word model's per-frame inference plus PortAudio's stream overhead
  -- both small, but nonzero, running for the entire time the backend
  process is alive, unlike the previous "poll every 5 seconds" approach
  which had idle gaps. Whether this nets out to more or less average idle
  CPU than the old polling approach was not measured; it's a reasonable
  hypothesis (continuous-but-tiny beats periodic-but-large) rather than a
  verified fact.

**Security & privacy review:** no telemetry, analytics, or cloud logging
was added — consistent with every prior review in this document. Two new
things worth naming explicitly: (1) the reflection engine reads recent
conversation history and sends it to a local Ollama instance to summarize
— this stays entirely on-device (Ollama is local), but it IS a new
automated process reading your conversation history without a per-run
prompt, which is different from every other memory write in this app
(which happen because the user or the AI, in a live turn, explicitly
triggered them); flagged here so it's a known, not hidden, behavior — the
`reflection_enabled` setting turns it off entirely if you'd rather it
didn't exist. (2) `setIgnoreCursorEvents`/autostart/tray are all new
surface area that runs with the same privileges as everything else in this
app (no sandboxing was added or removed) — autostart specifically defaults
to OFF and requires an explicit Settings toggle, deliberately not enabled
silently by this migration, since registering a program to run at every
login without being asked is the kind of thing this project's own "ask
before destructive/system actions" philosophy argues against doing quietly.

**Code quality review:** `voice_io.py` was a genuine, warranted refactor
(STT/TTS logic that would otherwise exist in two diverging copies across
`voice.py` and `voice_engine.py`) — consistent with this project's
standing "only refactor where it measurably helps" rule, not a style pass.
Every other change was additive. `voice_engine.py` itself is the largest
single file added to this project (deliberately — it's a genuinely more
complex piece of software than anything else here, a real async state
machine with concurrent producer/consumer tasks, not something that
benefits from being artificially split across files at this size).

**Remaining technical debt (honest list, supersedes §0.6's list where
overlapping):**
- Barge-in has no real acoustic echo cancellation — a sustained-energy
  heuristic, not a solved problem. Real AEC (e.g. via
  `webrtc-audio-processing` bindings) is the correct long-term fix.
- No in-app audio device picker — sounddevice uses whatever your OS
  default input/output device is; if you have multiple mics/speakers and
  want to choose, that's not exposed yet.
- Streaming is real for Ollama/LM Studio only; Claude/Gemini still use the
  single-chunk `ask()` wrapper (no latency win for cloud providers). Low
  priority since local is the default path this whole project is built
  around, but worth remembering if you switch providers.
- The knowledge graph has no UI — it's tool-callable by the AI but there's
  no way to browse/edit entities and relationships from the Settings panel
  yet.
- Packaging (a real installer bundling the Python backend so end users
  don't need a manual venv/pip setup) is still not started — the
  auto-spawn-backend code in `main.rs` only works for local development
  (it locates `backend/` via a compile-time path), not a distributable
  build. This was already flagged against Milestone 20 before either
  migration and remains the single biggest "not yet a real shippable app"
  gap.
- `tauri.conf.json`'s bundle icon array is still empty (flagged since
  Milestone 1) — the tray icon code guards against this (won't panic) but
  won't render a real icon until actual `.ico`/`.png` assets are added.
- None of the Rust/Tauri code has been compiled from any sandbox this
  project has been built in (no Rust toolchain has ever been available
  here) — every Tauri-layer change across both migrations is
  verified-against-documentation, not verified-by-build. This is the
  single largest verification gap in the whole project; prioritize
  `cargo tauri dev` on your real machine before trusting any of it.
- TypeScript type-checking could not be completed this pass due to the
  sandbox mount's file-truncation issue on TypeScript's/Vite's own
  dependency files (see the API verification methodology note above) —
  run `npx tsc --noEmit` yourself.

**Recommended future roadmap (not started, in rough priority order):**
1. Run `cargo tauri dev` for real and fix whatever Rust/Tauri issues
   surface — this has never been build-verified, ever, across this whole
   project's history.
2. Run `npx tsc --noEmit` for real and fix whatever TypeScript issues
   surface — verification of this was blocked in this sandbox specifically
   (see above), not skipped by choice.
3. Verify the always-on voice loop end-to-end on real hardware: does the
   wake word trigger reliably, does barge-in feel natural or need
   threshold tuning, does streaming TTS actually reduce perceived latency.
4. Real acoustic echo cancellation for barge-in.
5. A packaging pass: bundle the Python backend so this can become a real
   distributable installer instead of requiring a manual venv setup.
6. Real app icons (unblocks a proper Tauri build + a non-default tray
   icon).
7. A UI for browsing/editing the knowledge graph and goals, not just
   AI-tool-callable access to them.
8. Real token streaming for Claude/Gemini, if cloud providers turn out to
   be used often enough to matter.

---

## Appendix: v1 (legacy Python/Tkinter app) — full analysis

Everything below is the original codebase analysis, kept as the reference
for what v2 needs to port over. This app is not being modified as part of
the v2 rewrite unless explicitly requested.

## 1. What this actually is right now

This is a **local, Python-based, Tkinter-GUI voice assistant** for a single
Windows PC. It is NOT the React/Tauri/FastAPI/SQLite/Claude-API system
described in the "master project prompt" — that is a different, much larger
architecture that has not been started. Everything below documents the real,
working codebase as it exists on disk today.

Entry point: `python main.py` (visible console, for testing) or
`start_jarvis.vbs` / the Startup-folder shortcut (fully silent, via
`pythonw.exe`, auto-launches at Windows login).

## 2. Folder structure

```
jarvis/
├── main.py              148 lines — session loop, wake word -> active session -> sleep/quit
├── voice.py               80 lines — mic input (STT) + spoken replies (TTS) + confirm() helper
├── gemini_client.py      111 lines — Gemini chat session, tool wiring, system prompt, error handling
├── actions.py            124 lines — open app/url, run command, read/write file, list dir, datetime
├── assignments.py         92 lines — reads "Claude assignments" folder / due_dates.txt
├── google_services.py    375 lines — Calendar + Gmail via OAuth (read/write, search, delete-to-trash)
├── dashboard_bridge.py    29 lines — lets tool modules push updates to the UI without import cycles
├── ui.py                 380 lines — full-screen Tkinter HUD (radar, waveform, panels)
├── tray.py                51 lines — system tray icon (pystray), Quit menu
├── config.py               12 lines — loads GEMINI_API_KEY from .env
├── test_voice.py           16 lines — standalone TTS smoke test
├── start_jarvis.vbs         9 lines — silent launcher (pythonw, no console), used for auto-start
├── requirements.txt          9 lines
├── .env / .env.example    — GEMINI_API_KEY
├── README.md              — setup + usage docs (kept up to date alongside features)
└── venv/                  — local virtualenv (not committed anywhere, no git repo exists)

Desktop/ (outside the jarvis/ folder)
├── Claude assignments/    — user-maintained folder assignments.py reads from
└── jarvis_hud_dashboard.html  — standalone HTML/CSS/JS HUD demo, NOT wired into the app (see §8)
```

No `tests/` directory, no CI config, no git repository (`git status` fails —
"not a git repository").

## 3. Architecture (as built)

- **Runtime**: Python 3.12, single process, three threads:
  1. Main thread — Tkinter `mainloop()` (must own the GUI).
  2. Daemon thread — `pystray` tray icon event loop.
  3. Daemon thread — `jarvis_loop()`: wake-word wait -> active session -> Gemini calls.
  Cross-thread UI updates are marshaled via `root.after(0, ...)` from `ui.py`'s
  public methods (`show()`, `set_state()`, etc.) — this pattern is used
  consistently and correctly throughout.
- **AI brain**: Google Gemini (`google-genai` SDK), model `gemini-3.1-flash-lite`
  (recently switched from `gemini-2.5-flash` — see §7). A single long-lived
  `chats.create(...)` session with **automatic function calling**: plain
  Python functions are passed directly as `tools`, Gemini decides when to call
  them based on docstrings/type hints, the SDK executes them locally and feeds
  results back. No manual tool-call parsing anywhere.
- **Voice**: `SpeechRecognition` (Google's free web STT — network dependent)
  for input, a fresh `pyttsx3.init()` engine per call for output (works around
  a known Windows bug where a reused engine goes silent after one utterance).
- **Dashboard**: Borderless, topmost, full-screen Tkinter window
  (`overrideredirect(True)`), hidden by default, shown on wake/request. All
  visuals (radar rings, scan sweep, waveform bars, corner-bracket panels) are
  hand-drawn on `tk.Canvas` with a ~25fps animation loop (`root.after(40,...)`).
- **Background execution**: `pythonw.exe` (no console) + `pystray` tray icon
  + a `.vbs` launcher placed in the Windows Startup folder for auto-start at
  login. No Windows Service, no process supervisor/restart-on-crash.
- **Persistence**: None beyond OAuth's `token.json` cache. Conversation
  history lives only in Gemini's in-memory chat session for the life of the
  process — nothing is written to disk, no database of any kind exists.

## 4. Completed features

**Voice / session model**
- Wake word ("Hey Jarvis" / "Jarvis"), continuous multi-command sessions with
  no need to repeat the wake word.
- Stop phrases ("go back to sleep", "stop listening", etc. — normalized via
  regex + substring match, not exact match) vs. quit phrases ("quit", "exit").
- Typed-input fallback when no microphone is present (`OSError` from
  `sr.Microphone()`).
- Spoken "yes"/"no" confirmation (`voice.confirm()`) gating every
  destructive/sending action, with typed fallback.

**Tools exposed to Gemini** (`gemini_client.py` tools list)
- `open_application`, `open_url` — hide the dashboard first since these need
  the screen.
- `run_command` — shell command execution, confirm-gated.
- `read_file`, `write_file` (confirm-gated), `list_directory`, `get_datetime`.
- `get_assignments` — reads local "Claude assignments" folder, with or
  without a `due_dates.txt` (parses/sorts/flags overdue or due-soon).
- `get_calendar_events`, `create_calendar_event`, `edit_calendar_event`,
  `delete_calendar_event` — Google Calendar v3, all writes confirm-gated,
  edit/delete match an upcoming event by fuzzy text query.
- `get_recent_emails`, `search_emails` — Gmail v1 read/search.
- `compose_email` — creates a Gmail draft, confirms, sends only on "yes"
  (otherwise leaves it as a draft).
- `delete_email` — finds best match via Gmail search, confirms, moves to
  Trash (`messages.trash`, reversible for 30 days — never a hard delete).

**Dashboard UI**
- Full-screen HUD: header (title, tagline, status dot, live clock), center
  radar module (dashed rings, N/S/E/W ticks, crosshair, rotating scan sweep
  whose speed varies by state, pulsing core circle with state label),
  9-bar waveform, status pill, YOU>/JARVIS> transcript line, two
  corner-bracketed side panels (Assignments, Info/Calendar/Gmail).
- Shows on wake or "open the dashboard"; hides immediately for actions that
  need the screen; auto-fades a few seconds after a normal reply.
- State-driven color system (idle/listening/thinking/speaking -> cyan/
  bright-cyan/amber/green) reflected in ring color, header accent line,
  panel accents, and status dot.

**Reliability / error handling**
- `gemini_client._friendly_error()` pattern-matches quota/permission/timeout
  errors into short, speakable sentences — raw API exceptions are never read
  aloud, only printed to console.
- Fixed: model was over-eagerly calling `write_file` to "answer" questions
  (e.g. "how do I connect my email") instead of just speaking the answer.
  Fixed via explicit system-instruction guidance and a tightened `write_file`
  docstring — only call it on an explicit save/write/create request.
- Fixed: Gemini free-tier quota was capped at 20 requests/day on
  `gemini-2.5-flash` for this Google Cloud project (confirmed via AI Studio's
  Rate Limit page, not a bug — an actual account-level limit). Mitigated by
  switching the model to `gemini-3.1-flash-lite`, which gets 500 requests/day
  free on the same account. This raises the ceiling but does not remove it —
  no backoff/queueing/fallback model exists if it's hit again.

**Background operation**
- `start_jarvis.vbs` launches Jarvis fully silently via the venv's
  `pythonw.exe`, no console window ever appears.
- A shortcut to that script is installed in the Windows Startup folder
  (`shell:startup`) so Jarvis auto-starts at login.
- System tray icon (blue circle, "J") with a "Quit Jarvis" menu item;
  `set_status()` / `notify()` used for lightweight status surfacing.

## 5. Dependencies (`requirements.txt`)

| Package | Purpose |
|---|---|
| `google-genai` | Gemini API client + automatic function calling |
| `SpeechRecognition` | Microphone capture + Google Web Speech STT |
| `pyttsx3` | Offline text-to-speech |
| `pyaudio` | Microphone backend for SpeechRecognition |
| `python-dotenv` | Loads `.env` |
| `pystray` | System tray icon |
| `Pillow` | Generates the tray icon image |
| `google-auth-oauthlib` | OAuth2 "installed app" flow for Calendar/Gmail |
| `google-api-python-client` | Calendar v3 / Gmail v1 API clients |

No test framework, no linter, no type checker, no logging library, no HTTP
framework, no database driver — none of these are installed.

## 6. Coding style observed

- Small, single-responsibility modules; each new capability is a plain
  function with a clear docstring + type hints (Gemini reads these directly —
  this is the primary "API contract" in the codebase).
- `dashboard_bridge.py` exists solely to let `actions.py` /
  `google_services.py` / `assignments.py` push UI updates without importing
  `ui.py` directly (avoids import cycles) — a deliberate, consistently
  applied pattern.
- All destructive/sending actions funnel through the same
  `voice.confirm(description)` helper — no duplicated confirmation logic.
- Thread safety handled via `root.after(0, fn, *args)` marshaling from every
  public `JarvisUI` method — consistently applied, no direct cross-thread
  Tkinter calls anywhere.
- Error handling favors short, user-facing strings over raised exceptions
  bubbling to the user; raw exceptions are printed to console for debugging.
- No logging framework — everything is `print()`. This becomes a real gap
  once running under `pythonw` (no console), since printed diagnostics are
  now invisible when something goes wrong in the backgrounded/auto-start
  configuration.
- No automated tests. `test_voice.py` is a manual, human-in-the-loop TTS
  smoke test, not part of any suite.

## 7. Known issues / technical debt

- **No version control.** No git repo anywhere in the project. Every change
  so far has been applied directly to the live files with no history/rollback.
- **No logging framework.** Under the silent `pythonw` launch path (which is
  now the default via Startup), all `print()` diagnostics are lost — there is
  currently no way to see why something failed after the fact.
- **Unbounded chat history.** `gemini_client.py` keeps one long-lived
  `_chat` session for the process lifetime with no trimming/summarization —
  long-running sessions could eventually hit context limits or drift.
- **No persistent memory.** All conversation context is lost on restart;
  there is no database, vector store, or preferences file of any kind.
- **STT is network-dependent** on Google's free web Speech API via
  `SpeechRecognition` — adds latency, has no documented rate-limit/SLA, and
  wake-word detection stops working entirely offline.
- **Fragile event matching.** `edit_calendar_event` / `delete_calendar_event`
  match "the" event via a fuzzy text query against upcoming events and just
  take the first result — ambiguous titles could match the wrong event.
- **Hardcoded paths.** `start_jarvis.vbs` hardcodes
  `C:\Users\janiy\OneDrive\Desktop\jarvis\...` — breaks if the folder is
  moved or the project is used under a different Windows account.
- **No settings UI.** All configuration (API key, assignments folder path,
  TTS rate) requires manually editing `.env` or source files.
- **Manual Google Cloud setup.** Calendar/Gmail access requires the user to
  create their own OAuth client in Google Cloud Console by hand — no guided
  in-app flow.
- **No plugin system.** Every new tool requires editing imports + the
  `tools` list in `gemini_client.py` directly — there's no registration
  mechanism for adding capabilities without touching core files.
- **Gemini free-tier ceiling still exists.** 500 requests/day on
  `gemini-3.1-flash-lite` is much better than 20/day, but there is still no
  fallback model, backoff, or request queueing if it's ever exhausted again.
- **Single monitor assumption.** The dashboard always sizes itself to
  `winfo_screenwidth()`/`winfo_screenheight()` of the primary display; no
  multi-monitor placement logic exists.

## 8. Unintegrated assets

- **`Desktop/jarvis_hud_dashboard.html`** — a standalone, single-file HTML/
  CSS/JS "sci-fi HUD" dashboard built on request as a design reference
  (neon-cyan glassmorphism, orbital audio waveform, boot-sequence animation,
  calendar + "SECURE_COMMS_INBOUND" mail panels). It is a real, working demo
  you can open directly in a browser, but **it is not wired into `main.py` or
  `ui.py`** — saying "Hey Jarvis" today still opens the Tkinter dashboard
  described in §4. Wiring it in would require replacing Tkinter with an
  embedded web view (e.g. `pywebview`) and rewriting `ui.py`'s public API
  (`show/hide/set_state/set_conversation/...`) to drive
  `window.JarvisHUD.*` calls in the page instead of Tkinter canvas draws —
  a real architectural change, not yet started.

## 9. Missing capabilities (relative to the long-term "premium assistant" vision)

Not implemented at all today: vision (webcam/screen OCR/object or face
detection), gesture control, desktop window management / mouse / keyboard /
clipboard automation, browser automation beyond opening a URL, "mode" style
routines (Study Mode, Gaming Mode, etc.), a plugin architecture, a settings
UI, multi-monitor support, semantic/long-term memory, streaming
speech-to-text or interruptible speech synthesis, and any non-Tkinter/
non-web-based frontend framework (React, Tauri, FastAPI backend, SQLite,
vector DB — none of this exists in the current codebase).

## 10. Completed milestones (informal, not tied to any prior roadmap)

1. Core voice loop + Gemini tool-calling brain
2. Background/silent operation (tray icon, pythonw, no console)
3. Full-screen animated Tkinter dashboard (multiple design iterations)
4. Google Calendar integration (read/create/edit/delete)
5. Gmail integration (read/search/compose+send/delete-to-trash)
6. Robust spoken error handling (no raw API errors read aloud)
7. Gemini quota diagnosis + mitigation (model swap to raise the free ceiling)
8. Silent auto-start at Windows login (Startup-folder shortcut)
9. Standalone HTML HUD design concept built (not yet integrated)

## 11. Pending / next logical steps

Nothing is scheduled yet — see the open question about which roadmap this
project should follow (current Python/Tkinter stack extended incrementally,
vs. the much larger React/Tauri/FastAPI/SQLite/Claude-API architecture
described in the "master project prompt"). That decision determines whether
the next milestone is, e.g., "add a logging framework and settings file" or
"scaffold a new Tauri + FastAPI project alongside this one."
