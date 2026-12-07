"""Where does Jarvis's time go? (2026-10-23) Writes evals/results/latency.md."""
import io, os, sys, time, wave, statistics
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT); os.chdir(ROOT)
from dotenv import load_dotenv; load_dotenv()
rows = []
def timed(label, fn, n=2):
    times, note = [], ""
    for _ in range(n):
        t = time.time()
        try:
            out = fn()
            note = str(out)[:70].replace("\n", " ")
        except Exception as e:
            note = f"ERROR {type(e).__name__}: {str(e)[:80]}"
            times.append(time.time() - t); break
        times.append(time.time() - t)
    rows.append((label, f"{min(times):.2f}s", f"{statistics.median(times):.2f}s", note))
    print(rows[-1], flush=True)

import config, genai_factory
from google.genai import types
client = genai_factory.make_client(60)
FAST = config.GEMINI_FAST_MODEL

def gem(thinking=None, tools=False, prompt="What is the capital of Australia? One word."):
    kw = {}
    if thinking:
        kw["thinking_config"] = types.ThinkingConfig(thinking_level=thinking)
    if tools:
        from agent import catalog
        from agent.gateway import gateway
        decls = [types.FunctionDeclaration(name=d["name"], description=d["description"], parameters=d["parameters"])
                 for d in gateway.declarations()]
        kw["tools"] = [types.Tool(function_declarations=decls)]
        kw["automatic_function_calling"] = types.AutomaticFunctionCallingConfig(disable=True)
    r = client.models.generate_content(model=FAST, contents=prompt, config=types.GenerateContentConfig(**kw))
    return r.text

timed(f"{FAST}: default thinking, no tools", lambda: gem())
for level in ("minimal", "low"):
    timed(f"{FAST}: thinking={level}, no tools", lambda level=level: gem(level))
timed(f"{FAST}: default thinking + all tool schemas", lambda: gem(tools=True))
timed(f"{FAST}: thinking=minimal + all tool schemas", lambda: gem("minimal", tools=True))

import fast_lane
timed("groq fast lane (chit-chat)", lambda: fast_lane.answer("hey jarvis, how's it going?"))

# Full brain path, instrumented
import conversation_log, gemini_client as gc
conversation_log.log_turn = lambda *a, **k: None
try:
    import metacog; metacog.observe_turn = lambda *a, **k: None
except Exception: pass
calls = []
orig = gc._run_turn
def wrapped(prompt, model, **kw):
    t = time.time(); r = orig(prompt, model, **kw); calls.append((model, time.time() - t)); return r
gc._run_turn = wrapped
for p in ["What's the capital of Australia?", "What's on my calendar tomorrow?", "Explain in one sentence why the sky is blue."]:
    calls.clear()
    t = time.time(); reply = gc.ask(p); total = time.time() - t
    rows.append((f"ask(): {p}", f"{total:.2f}s", "", f"turns={[(m, round(s,1)) for m,s in calls]} reply={reply[:50]!r}"))
    print(rows[-1], flush=True)

# Speech: synthesize a test phrase with the local voice, then time speech-to-text
import voice
from pathlib import Path
wav_path = Path(ROOT, "evals", "results", "_stt_probe.wav")
timed("piper TTS: 2-sentence reply", lambda: voice._piper_synthesize(
    "Your calendar is clear tomorrow, sir. Anything else you'd like me to check?", wav_path) and "ok", n=2)
voice._piper_synthesize("What's on my calendar tomorrow?", wav_path)
data = open(wav_path, "rb").read()
import stt_whisper
timed(f"whisper local STT ({config.STT_WHISPER_MODEL})", lambda: stt_whisper.transcribe_wav_bytes(data), n=2)
import requests
def groq_stt():
    r = requests.post("https://api.groq.com/openai/v1/audio/transcriptions",
                      headers={"Authorization": f"Bearer {os.getenv('GROQ_API_KEY')}", "User-Agent": "jarvis/1.0"},
                      files={"file": ("a.wav", data, "audio/wav")}, data={"model": "whisper-large-v3-turbo"}, timeout=30)
    return r.json().get("text") if r.ok else f"{r.status_code} {r.text[:80]}"
timed("groq whisper-large-v3-turbo STT", groq_stt, n=2)
import speech_recognition as sr
def google_stt():
    with sr.AudioFile(wav_path) as src:
        audio = sr.Recognizer().record(src)
    return sr.Recognizer().recognize_google(audio)
timed("google free STT", google_stt, n=2)

out = ["# Jarvis latency profile", "", "| Step | Best | Median | Notes |", "|---|---|---|---|"]
out += [f"| {a} | {b} | {c} | {d.replace('|','/')} |" for a, b, c, d in rows]
open(os.path.join(ROOT, "evals", "results", "latency.md"), "w", encoding="utf-8").write("\n".join(out) + "\n")
