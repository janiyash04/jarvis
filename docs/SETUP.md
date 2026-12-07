# JARVIS setup guide

Everything here is free. Keys live only in `C:\dev\jarvis\.env`, which is gitignored.

## 1. Start, stop, restart

| What | How |
|---|---|
| Start | `start_jarvis.vbs` (runs hidden in the background) |
| Restart | Double-click `RESTART_JARVIS.cmd`, or send `/restart` on Telegram |
| Update + test + restart | `UPDATE_JARVIS.cmd` |
| Emergency stop | Ctrl + Shift + Alt + K |
| Check API keys | `CHECK_KEYS.cmd`, then read `check_keys_result.txt` |
| Logs | `jarvis.log`, or `/log` on Telegram |

Avoid killing `python.exe` in Task Manager. After 3 unclean exits Jarvis
starts in safe mode, which pauses Telegram and other optional features.

## 2. How Jarvis picks a brain

1. **Instant answers.** Time, date and system status are answered with no model call.
2. **Local quick commands** (`escalate.py`). Short commands such as "open spotify",
   "pause music" or "volume to 30" go to the local Ollama model first, with only
   safe tools. Its answer is kept only when the execution ledger proves the action
   happened. Otherwise the cloud takes over, told what already ran so nothing runs
   twice. If the local model is slow (over 12s) or keeps failing, it is benched
   automatically.
3. **Gemini fast ladder.** 3.5 Flash-Lite, then 3.1 Flash-Lite, for everyday turns.
4. **Gemini strong ladder.** 3.8, then 3.7, 3.6 and 3.5 Flash, for reasoning,
   research, creative work and anything on screen.
5. **Free backups,** used when Gemini is busy or out of quota:
   - NVIDIA (Kimi K3)
   - OpenRouter (Nemotron 3 Ultra; about 50 free requests a day)
   - Cerebras, Groq and Mistral, if you add their keys
6. **Local Ollama,** as a last resort when there is no internet.

Settings in `.env`:

- `LOCAL_FIRST=auto|on|off`
- `LOCAL_FIRST_TIMEOUT`
- `LOCAL_FIRST_MAX_SECONDS`
- `FREE_LLM_CHAIN` (provider order)
- `<PROVIDER>_MODEL` (to change a provider's model)

## 3. Adding more free AI keys

Add a line to `.env`, run `CHECK_KEYS.cmd`, then restart:

| Provider | Variable | Get a key at |
|---|---|---|
| Groq | `GROQ_API_KEY` | console.groq.com |
| Cerebras | `CEREBRAS_API_KEY` | cloud.cerebras.ai |
| Mistral | `MISTRAL_API_KEY` | console.mistral.ai |
| NVIDIA | `NVIDIA_API_KEY` | build.nvidia.com (done) |
| OpenRouter | `OPENROUTER_API_KEY` | openrouter.ai (done) |

## 4. Local model (Ollama)

Install Ollama, then run `ollama pull qwen3:8b`. On 16 GB RAM it's the best fit
for speed and tool use. Jarvis picks any installed chat model automatically, and
`OLLAMA_MODEL` in `.env` chooses one explicitly.

## 5. Telegram (works with the PC off)

Messages go through a Cloudflare Worker relay (`relay/worker.js`):

- **PC on:** the PC picks messages up within about 3 seconds and runs them with
  full tools.
- **PC off:** cloud Gemini answers questions using your profile and Google
  Search. Requests that need the PC are queued and run when it comes back.

| Command | Does |
|---|---|
| `/screen` | Sends a screenshot |
| `/live`, `/stoplive` | Live screen view, refreshed in one message |
| `/log` | Shows the latest log lines |
| `/selfcheck` | Shows a health and metacognition report |
| `/status` | Shows status |
| `/stop` | Cancels the current task |
| `/restart` | Restarts Jarvis cleanly |
| `/queue`, `/clearqueue` | Shows or clears requests queued while the PC was off |
| `/wake`, `/wakesetup` | Turns the PC on, or sets up the wake helper phone (see 5b) |

To update the relay, paste `relay/worker.js` into the Worker in the Cloudflare
dashboard and click Deploy.

## 5b. Turn the PC on from Telegram (Wake-on-LAN)

A switched-off PC can't hear the internet, so a spare Android phone on your home
Wi-Fi sends the wake signal for it. The PC must be on Ethernet.

1. Double-click `ENABLE_WAKE_ON_LAN.cmd` and approve the admin prompt. It sets
   up the network card and turns off Fast Startup.
2. In the BIOS, set Wake on LAN / Power On By PCI-E to **Enabled** and ErP to
   **Disabled**. The script prints your motherboard model.
3. Send `/wakesetup` to the bot and follow its steps on the phone (Termux,
   one paste).
4. Shut the PC down normally and send `/wake`, or "turn on my pc". The bot
   confirms when the signal is sent and again when Jarvis is back online.

Jarvis shares the PC's Ethernet address with the relay automatically. To
choose a different adapter, set `WAKE_MAC` in `.env`.

## 6. Google (Gmail and Calendar)

`credentials.json` is the OAuth client and `token.json` is your sign-in. If Google
access breaks, delete `token.json` and ask Jarvis about your email; it reopens
the sign-in.

## 7. Computer use and screen watching

- **Operate the computer:** "Jarvis, on my screen, …" hands the task to
  `computer_use.py`, a screenshot, act and verify loop.
- **Watch the screen:** `watch.screen_start` keeps a timeline of what changed on screen.
- **Backup vision models:** NVIDIA, OpenRouter and Groq, used when Gemini is busy.
- **Safety:** risky clicks need your confirmation, which works over Telegram too.
  Password and banking windows stop the run.

## 8. Tests

```
venv\Scripts\python -m pytest -q
```
