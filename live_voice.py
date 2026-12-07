"""Realtime voice mode: Gemini Live, speech in -> speech out (2026-10-30).

The classic pipeline runs three things one after another -- speech-to-text,
the model, text-to-speech -- and each adds delay. Gemini Live hears and speaks
in one streaming model, so it answers in well under a second, sounds natural,
and can be interrupted mid-sentence.

What stays the same:
  * "Hey Jarvis" still wakes it (main.jarvis_loop); this module runs ONE
    active session and returns when it ends.
  * Every tool call goes through the normal agent gateway -- the same
    catalogue, permission checks, confirmations and verification ledger.
  * Stop / sleep / quit phrases work (read from Live's own transcript).

Fallback: if Live can't connect (no quota, model unavailable, no network)
run_session() returns "unavailable" BEFORE anything was said, and main.py
runs the classic session instead. A failure parks Live for a while so every
wake doesn't pay a failed connect.

Settings (.env): VOICE_MODE=live|classic, LIVE_MODEL, LIVE_VOICE,
LIVE_IDLE_SECONDS.
"""
from __future__ import annotations

import asyncio
import os
import queue
import re
import threading
import time

IN_RATE = 16000            # what Live expects from the mic
OUT_RATE = 24000           # what Live sends back
CHUNK = 1600               # 100 ms of mic audio per send
_parked_until = 0.0
_PARK_SECONDS = 600


def model() -> str:
    return os.getenv("LIVE_MODEL", "").strip() or "gemini-3.8-live"


def voice_name() -> str:
    return os.getenv("LIVE_VOICE", "").strip() or "Charon"


def idle_seconds() -> float:
    try:
        base = float(os.getenv("LIVE_IDLE_SECONDS", "25"))
    except ValueError:
        base = 25.0
    try:  # mid-game, hang up quickly so the mic isn't left open to voice chat
        import game_mode
        if game_mode.active():
            return min(base, 10.0)
    except Exception:
        pass
    return base


def enabled() -> bool:
    mode = os.getenv("VOICE_MODE", "live").strip().lower()
    return mode == "live" and time.time() >= _parked_until and bool(os.getenv("GEMINI_API_KEY", "").strip())


def park(reason: str, seconds: float = _PARK_SECONDS) -> None:
    global _parked_until
    _parked_until = time.time() + seconds
    print(f"[live] Realtime voice unavailable ({reason}) -- using the classic voice for {int(seconds // 60)} min.")


# ---------------------------------------------------------------- helpers

def _rms(pcm: bytes) -> float:
    import numpy as np
    samples = np.frombuffer(pcm, dtype=np.int16)
    return float(np.sqrt(np.mean(samples.astype(np.float64) ** 2))) if samples.size else 0.0


def _norm(text: str) -> str:
    return re.sub(r"[^\w\s']", " ", (text or "").lower()).strip()


def system_instruction() -> str:
    try:
        import gemini_client
        base = gemini_client._prompt_composer.compose("")
    except Exception:
        base = "You are JARVIS, the user's personal assistant on their Windows PC."
    return base + (
        "\n\n## realtime_voice\n"
        "You are talking out loud in real time. Answer in one or two short spoken sentences; "
        "no lists, markdown, URLs or file paths read aloud. Use your tools for anything on the PC. "
        "Never say something is done, open, sent or changed unless a tool result in THIS conversation "
        "says state=verified or succeeded; if a tool failed or was declined, say so plainly. "
        "Before calling a tool, say nothing or at most 'One moment' -- never announce the result "
        "(e.g. 'Initiating shutdown') before the tool result comes back. Some actions are confirmed "
        "with the user by a separate prompt; wait for the result and report it.\n"
        "Speech-to-text can mishear. If a request is odd or risky and the words are unclear, "
        "ask what they meant instead of acting.\n"
        "Only respond when you're being spoken to. If what you hear is the owner talking to other people, "
        "game or voice-chat audio, a video, or chatter that isn't a request for you -- including speech in "
        "another language that isn't addressed to you -- stay completely silent and don't reply. "
        "Reply in English unless the owner clearly asks you something in another language."
    )


def _tool_config(types):
    try:
        from agent.gateway import gateway
        decls = [
            types.FunctionDeclaration(name=d["name"], description=d["description"], parameters=d["parameters"])
            for d in gateway.declarations()
        ]
        return [types.Tool(function_declarations=decls)]
    except Exception as exc:
        print(f"[live] Tools unavailable for realtime voice ({exc}).")
        return []


def build_config(types, *, with_voice: bool = True):
    kwargs = dict(
        response_modalities=["AUDIO"],
        system_instruction=system_instruction(),
        tools=_tool_config(types),
        input_audio_transcription=types.AudioTranscriptionConfig(),
        output_audio_transcription=types.AudioTranscriptionConfig(),
    )
    if with_voice:
        kwargs["speech_config"] = types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice_name())))
    return types.LiveConnectConfig(**kwargs)


def run_tool(name: str, args: dict, prompt: str, ledger=None) -> dict:
    """Execute one model-requested tool through the normal gateway. Passing
    the same ledger for one user request keeps the gateway's per-request
    rules working (e.g. a declined confirmation is not asked again)."""
    from agent.gateway import gateway
    from agent.ledger import ActionState, ExecutionLedger
    record = gateway.execute(name, dict(args or {}), ledger if ledger is not None else ExecutionLedger(),
                             grounding=(prompt,))
    return {
        "tool": name,
        "state": record.state.value,
        "verified": record.state is ActionState.VERIFIED,
        "message": (record.message or "")[:2000],
        "data": record.data if isinstance(record.data, dict) else {},
        "error_code": record.error_code,
    }


def chime(rising: bool = True) -> bytes:
    """A soft two-note chime at OUT_RATE (wake = rising, end = falling)."""
    import numpy as np
    notes = (660.0, 990.0) if rising else (880.0, 590.0)
    out = []
    for f in notes:
        t = np.arange(int(OUT_RATE * 0.09)) / OUT_RATE
        env = np.minimum(1, t / 0.01) * np.exp(-t * 18)
        out.append((np.sin(2 * np.pi * f * t) * env * 5000).astype(np.int16))
    return np.concatenate(out).tobytes()


# ---------------------------------------------------------------- audio I/O

class _Player:
    """Plays 24 kHz PCM from a queue on its own thread; flushable on barge-in."""

    def __init__(self, pa):
        self._q: queue.Queue = queue.Queue()
        self._stream = pa.open(format=8, channels=1, rate=OUT_RATE, output=True)  # 8 = paInt16
        self._stop = threading.Event()
        self.last_audio = 0.0
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while not self._stop.is_set():
            try:
                chunk = self._q.get(timeout=0.1)
            except queue.Empty:
                continue
            self.last_audio = time.time()
            try:
                self._stream.write(chunk)
            except Exception:
                pass
            self.last_audio = time.time()

    def play(self, pcm: bytes):
        self._q.put(pcm)

    def flush(self):
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass

    @property
    def speaking(self) -> bool:
        return not self._q.empty() or time.time() - self.last_audio < 0.35

    def close(self):
        self._stop.set()
        try:
            self._stream.stop_stream()
            self._stream.close()
        except Exception:
            pass


# ---------------------------------------------------------------- session

class LiveSession:
    """One wake-word session. hooks: dict of callables from main.py
    (on_state(state, text), on_turn(user, reply), is_stop(text) -> 'sleep'|'quit'|'stop'|None,
    should_end() -> bool)."""

    def __init__(self, hooks: dict | None = None, opening_text: str | None = None):
        self.hooks = hooks or {}
        self.opening_text = opening_text
        self.ended_because = ""
        self.spoke = False
        self._user_text = ""
        self._reply_text = ""
        self._ledger = None
        self._last_user_activity = time.time()
        self._tool_running = threading.Event()
        self._end = asyncio.Event() if False else None  # created inside the loop

    def _hook(self, name, *args):
        fn = self.hooks.get(name)
        if fn:
            try:
                return fn(*args)
            except Exception as exc:
                print(f"[live] hook {name} failed: {exc}")
        return None

    async def _mic(self, session, types, player, pa):
        import voice
        threshold = getattr(voice, "BARGE_IN_RMS_THRESHOLD", 1800)
        stream = pa.open(format=8, channels=1, rate=IN_RATE, input=True, frames_per_buffer=CHUNK)
        silence = b"\x00" * (CHUNK * 2)
        loud_streak = 0
        try:
            while not self._end.is_set():
                data = await asyncio.to_thread(stream.read, CHUNK, False)
                if self._tool_running.is_set():
                    continue  # a tool may be asking for confirmation on the classic mic
                level = _rms(data)
                if player.speaking:
                    # No echo cancellation on PC speakers: only a clearly louder,
                    # sustained voice counts as the user talking over Jarvis.
                    loud_streak = loud_streak + 1 if level > threshold else 0
                    out = data if loud_streak >= 2 else silence
                else:
                    loud_streak = 0
                    out = data
                    if level > threshold * 0.35:
                        self._last_user_activity = time.time()
                await session.send_realtime_input(
                    audio=types.Blob(data=out, mime_type=f"audio/pcm;rate={IN_RATE}"))
                if (not player.speaking and not self._tool_running.is_set()
                        and time.time() - self._last_user_activity > idle_seconds()):
                    self.ended_because = "idle"
                    self._end.set()
                if self._hook("should_end"):
                    self.ended_because = self.ended_because or "stopped"
                    self._end.set()
        finally:
            try:
                stream.stop_stream()
                stream.close()
            except Exception:
                pass

    async def _receive(self, session, types, player):
        while not self._end.is_set():
            async for msg in session.receive():
                if self._end.is_set():
                    return
                if getattr(msg, "go_away", None) is not None:
                    self.ended_because = "session_time_limit"
                    self._end.set()
                    return
                sc = getattr(msg, "server_content", None)
                if sc is not None:
                    it = getattr(sc, "input_transcription", None)
                    if it is not None and getattr(it, "text", None):
                        self._user_text += it.text
                        self._last_user_activity = time.time()
                        verdict = self._hook("is_stop", self._user_text)
                        if verdict:
                            self.ended_because = verdict
                            player.flush()
                            self._end.set()
                            return
                    ot = getattr(sc, "output_transcription", None)
                    if ot is not None and getattr(ot, "text", None):
                        self._reply_text += ot.text
                    if getattr(sc, "interrupted", False):
                        player.flush()  # the user talked over Jarvis
                    turn = getattr(sc, "model_turn", None)
                    if turn is not None:
                        for part in turn.parts or []:
                            blob = getattr(part, "inline_data", None)
                            if blob is not None and blob.data:
                                if self._tool_running.is_set():
                                    continue  # one voice at a time: a confirmation may be speaking
                                if not self.spoke:
                                    self._hook("on_state", "speaking", "")
                                self.spoke = True
                                player.play(blob.data)
                    if getattr(sc, "turn_complete", False):
                        user, reply = self._user_text.strip(), self._reply_text.strip()
                        # A tool call ends a model turn with no speech; keep
                        # the user's words until the spoken reply arrives so
                        # the log/dashboard show one exchange, not two halves.
                        if reply:
                            print(f"You: {user}\nJarvis: {reply}")
                            self._hook("on_turn", user, reply)
                            self._user_text = self._reply_text = ""
                            self._ledger = None
                        self._last_user_activity = time.time()
                        self._hook("on_state", "listening", "")
                tc = getattr(msg, "tool_call", None)
                if tc is not None and tc.function_calls:
                    await self._run_tools(session, types, tc.function_calls, player)

    async def _run_tools(self, session, types, calls, player):
        self._hook("on_state", "thinking", "Working...")
        responses = []
        self._tool_running.set()
        player.flush()
        try:
            for fc in calls:
                print(f"[live] tool {fc.name} {dict(fc.args or {})}")
                try:
                    if self._ledger is None:
                        from agent.ledger import ExecutionLedger
                        self._ledger = ExecutionLedger()
                    result = await asyncio.to_thread(run_tool, fc.name, dict(fc.args or {}),
                                                     self._user_text, self._ledger)
                except Exception as exc:
                    result = {"tool": fc.name, "state": "failed", "verified": False, "message": str(exc)[:300]}
                print(f"[live]   -> {result.get('state')} {result.get('message', '')[:120]}")
                responses.append(types.FunctionResponse(id=fc.id, name=fc.name, response=result))
        finally:
            self._tool_running.clear()
            self._last_user_activity = time.time()
        await session.send_tool_response(function_responses=responses)

    async def _main(self):
        from google.genai import types
        import genai_factory
        import voice
        self._end = asyncio.Event()
        client = genai_factory.make_client(60.0)
        pa = voice._get_pyaudio()
        player = _Player(pa)
        try:
            try:
                ctx = client.aio.live.connect(model=model(), config=build_config(types))
                session = await asyncio.wait_for(ctx.__aenter__(), timeout=8)
            except Exception as exc:
                if "voice" in str(exc).lower():
                    ctx = client.aio.live.connect(model=model(), config=build_config(types, with_voice=False))
                    session = await asyncio.wait_for(ctx.__aenter__(), timeout=8)
                else:
                    raise
            try:
                self._hook("on_state", "listening", "Listening (realtime)...")
                if self.opening_text:
                    await session.send_realtime_input(text=self.opening_text)
                else:
                    player.play(chime(True))
                tasks = [asyncio.create_task(self._mic(session, types, player, pa)),
                         asyncio.create_task(self._receive(session, types, player))]
                await self._end.wait()
                while player.speaking:  # let a goodbye finish
                    await asyncio.sleep(0.05)
                player.play(chime(False))
                await asyncio.sleep(0.3)
                for t in tasks:
                    t.cancel()
            finally:
                try:
                    await ctx.__aexit__(None, None, None)
                except Exception:
                    pass
        finally:
            player.close()


def run_session(hooks: dict | None = None, opening_text: str | None = None) -> str:
    """Run one realtime session. Returns why it ended: 'idle', 'sleep', 'quit',
    'stop', 'session_time_limit', 'error', or 'unavailable' (nothing was said --
    the caller should run the classic session instead)."""
    if not enabled():
        return "unavailable"
    live = LiveSession(hooks, opening_text)
    try:
        asyncio.run(live._main())
    except Exception as exc:
        text = f"{type(exc).__name__}: {exc}"
        if not live.spoke:
            low = text.lower()
            quota = any(k in low for k in ("429", "quota", "resource_exhausted"))
            park(text[:140], _PARK_SECONDS if quota else 120)
            return "unavailable"
        print(f"[live] Session ended with an error ({text[:200]}).")
        return "error"
    return live.ended_because or "idle"
