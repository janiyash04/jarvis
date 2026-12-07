# COMPARISON.md — Our JARVIS vs. the field (2026-07-15)

Surveyed: Huw Prosser's JARVIS, ManinaLabs J.A.R.V.I.S. (Sam Manina),
Stanford OpenJarvis, OpenClaw, Open Interpreter, Leon AI, Martin (YC), plus
the commercial giants for context. Verdict up front: **nobody combines a
real desktop body, a real voice pipeline, and a real security layer the way
ours does — but almost everyone beats our brain infrastructure.**

---

## The competitors

### 1. Huw Prosser's JARVIS (the Instagram/TikTok one)
The public repo (jarvis-mlx) is his old base: **Whisper STT + a local LLM
(Phi-3/Mistral/Llama on Apple MLX) + MeloTTS**, fully offline on a MacBook,
with fine-tuning as the recommended path for both voice and behavior. His
current private build (from his content) adds realtime vision search; he
also built the Fury SDK agent harness.

**Has that we don't:** 100% local voice→LLM→TTS loop (zero cloud, zero
quota, low latency); a *fine-tuned* model for persona — his sounds right
natively, ours begs flash-lite via prompt; realtime vision search.
**We have that he doesn't (public):** 90+ tools, the HUD shell, window
embedding, memory system, automation/teach mode, security layer, tests —
his public repo is a voice loop, not an assistant platform.
**Steal:** the local stack philosophy, and fine-tuning a small model on
JARVIS-style dialogue for the persona.

### 2. ManinaLabs J.A.R.V.I.S. (Sam Manina / driftworksstudios)
Important context: this is an **early-access paid kit** — templates,
architecture guides, and coaching, not a shipped open product. You're
comparing against demo reels and a landing page. Claimed capabilities:
wake-word + interruptible low-latency voice, **persistent vector memory**,
file management, **headless browser-automation agents**, app control,
**multi-agent planning/delegation/self-checking**, trigger-based workflow
automation, personal knowledge base ("second brain"), live diagnostics,
"neural HUD."

**Has that we don't:** vector memory + knowledge-base RAG; headless browser
agents; multi-agent self-checking workflows; and honestly — marketing.
**We have that they don't:** a verifiable working system (theirs sells the
*approach*); deterministic security (tokens, audit chain, emergency stop);
native window embedding (their demos launch apps; ours pulls them INTO the
HUD); verification engine; 208 tests.
**Steal:** the knowledge-base framing (ask questions across everything
you've fed it) and trigger-based automation — both partially exist in our
automation/ and memory_system/ already.

### 3. Stanford OpenJarvis (covered in detail previously)
Local-first models (Ollama/vLLM/llama.cpp), hardware-aware `jarvis init`/
`doctor`, MCP tools, A2A, semantic indexing, learning loop (SFT/LoRA/DSPy
from local traces), efficiency telemetry, 26+ channels, cron scheduler,
30+ benchmark evals. **The brain-platform benchmark.** No voice pipeline,
no desktop embodiment, no HUD.

### 4. OpenClaw (~100k+ GitHub stars, the 2026 breakout)
Autonomous assistant on your own hardware; **29 messaging channels**
(WhatsApp/Telegram/Discord/Slack/iMessage...); **community skills ecosystem
shipping daily**; persistent local memory; **proactive monitoring** ("watch
my inbox, alert me"); full system control; browser automation.
**Has that we don't:** channel presence, skills ecosystem scale,
proactivity, always-on server deployment model.
**We have that it doesn't:** voice-first embodiment, HUD, wake word,
barge-in, and above all SAFETY — OpenClaw's "genuine control, let it run"
model is famously scary; our permission engine/confirmation/audit design is
the grown-up version.
**Steal:** proactive monitors, a Telegram/WhatsApp channel, the
skills-folder concept (maps directly onto our M15 plugin SDK).

### 5. Open Interpreter
Natural language → locally executed code, confirmation at each step.
Bounded, honest, good at "terminal tasks." Effectively a much stronger
`run_command`: an iterative code agent instead of our one-shot with a
spoken yes. **Steal:** a sandboxed iterative code-execution tool with
per-step confirmation.

### 6. Leon AI
The long-running open-source voice assistant (skills, offline focus). v2
core still in flux; more a community direction than a daily driver. We are
ahead of it in practice.

### 7. Martin (YC-backed, commercial, "your AI like Jarvis")
iOS/web; **text him, call him, email him**; manages calendar, inbox, Slack,
to-dos; long-term memory; **proactive daily briefings**. The polish
benchmark for "assistant that reaches you anywhere."
**Has that we don't:** phone-native presence, email-as-interface, deep
inbox/calendar workflows (ours are basic Google tools), proactive briefings.
**We have that it doesn't:** everything local/desktop — Martin can't touch
your PC, embed windows, see your screen, or run offline. And you own yours.

### 8. Context: the giants (Copilot, ChatGPT desktop voice, Gemini Live)
Unbeatable raw model quality and voice latency; zero personal embodiment,
no HUD, no local control depth, no ownership. Not the game we're playing —
but they set user expectations for voice latency (<1s). That's the bar.

---

## The scoreboard

What the field has that we're missing (frequency across competitors):
1. **Local model inference** — Huw, OpenJarvis, OpenClaw, Leon. Our single
   biggest gap; causes our quota, latency, and privacy problems.
2. **Vector memory / personal knowledge base (RAG)** — Manina, OpenJarvis,
   OpenClaw, Martin.
3. **Proactivity** (briefings, monitors, scheduled autonomy) — OpenClaw,
   Martin, OpenJarvis, Manina.
4. **Multi-agent orchestration / self-checking workflows** — Manina,
   OpenJarvis, OpenClaw.
5. **Messaging/phone channel presence** — OpenClaw (29), OpenJarvis (26+),
   Martin (text/call/email).
6. **Skills/community ecosystem** — OpenClaw skills, OpenJarvis MCP.
7. **Fine-tuned persona model** — Huw (the only real fix for "sounds like
   an AI").
8. **Headless browser agent** — Manina, OpenClaw (we deliberately scoped
   Playwright out; worth revisiting as an *agent*, not just tabs).
9. **Realtime vision search** — Huw.
10. **Iterative code execution agent** — Open Interpreter.

What WE have that nobody else in this list has (all of them together):
- **Native window embedding** — apps pulled inside the HUD as live widgets.
  Genuinely unique; no competitor even attempts it.
- **The full JARVIS body on Windows**: wake word + barge-in + trained Piper
  JARVIS voice + kiosk HUD + orb + gesture/hand-cursor + camera HUD +
  screen vision with capture-exclusion.
- **A real security architecture**: scoped single-use confirmation tokens,
  permission engine, hash-chained audit, emergency-stop fan-out, prompt-
  injection labeling. The field is years behind here (OpenClaw especially).
- **Verification engine**: we *observe* that an action happened and report
  PARTIAL when we can't — everyone else just says "done."
- **Teach-mode automation** with approval, versioning, and schema-checked
  playback.
- **Engineering discipline**: 208 tests, diagnostics/self-check, crash
  recovery + safe mode, performance budgets. None of the hobbyist builds
  have this; it's why ours can become a *product* and theirs stay demos.

---

## The plan: best in the world

Our unique position, stated plainly: **the only assistant with a body, a
voice, and a conscience.** Everyone else is a brain in a chat window. The
strategy is not to chase their features one-by-one — it's to graft the
field's brain advances onto the body nobody else has.

**Phase A — close the brain gap (the four that matter):**
1. Local model tier via an Ollama adapter in providers/ (kills quota,
   enables everything below). Route: local for chat/summarization, Gemini
   for heavy tool-calling. [OpenJarvis/Huw pattern]
2. Vector memory over the existing memory_system SQLite + document
   ingestion = the "second brain." [Manina/OpenClaw pattern]
3. Proactivity engine: morning briefing, inbox/calendar monitors, battery/
   system alerts, scheduled automations (automation/ already has triggers —
   wire time + event triggers to real feeds). [Martin/OpenClaw pattern]
4. Persona fine-tune: LoRA a small local model (Qwen 8B) on JARVIS-register
   dialogue; use it for the conversational tier. Prompting (done today)
   gets 70% there; the fine-tune gets the last 30%. [Huw pattern]

**Phase B — extend the body's lead:**
5. Realtime vision search: continuous (opt-in) screen/camera context +
   "what am I looking at" answered instantly. [Beat Huw at his own demo]
6. Browser agent: Playwright-backed "go do this on the web" with our
   verification engine watching each step — safer than OpenClaw's version
   by design.
7. Iterative code agent (Open Interpreter-style) inside our confirmation
   framework.
8. Voice latency to <1s: local wake word + faster-whisper + sentence-
   pipelined Piper streaming (ROADMAP Tier 1). The giants set this bar.

**Phase C — reach and ecosystem:**
9. Telegram/WhatsApp channel + phone PWA: JARVIS in your pocket, briefings
   that follow you. [Martin/OpenClaw pattern]
10. Dogfood the M15 plugin SDK into an OpenClaw-style skills folder +
    MCP client so community/tool ecosystems plug in.
11. Publish it. Ours with its security story + embedding + voice is a
    legitimately differentiated open-source release; the audience Huw and
    Manina monetize with reels and kits would use a real one.

**The moat to protect while doing all this:** the security layer, the
verification engine, and window embedding. Never trade them for speed —
they're the three things no one else has and the reason a "best in the
world" claim can survive contact with OpenClaw's 100k stars.
