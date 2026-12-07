"""
Handles microphone input (speech-to-text) and spoken replies (text-to-speech).

2026-07-10 "real Jarvis 1" pass -- three explicit requests, in order:

1. "try finding real jarvis voice" (first pass) -- pyttsx3/SAPI voices
   sound robotic. Added edge-tts (Microsoft Edge's free neural
   text-to-speech, no API key needed) as a real upgrade over pyttsx3,
   using en-GB-RyanNeural. Kept as the SECONDARY voice after the change
   below. Played back via pygame.mixer, which loads and plays audio
   directly and -- critically -- has a real .stop() for instant
   interruption, which pyttsx3's engine.runAndWait() has no equivalent of
   (exactly why it couldn't support barge-in at all).

2. "find the actual jarvis voice" (second pass) -- a real, community-
   trained Piper voice model (github.com/jgkawell/jarvis on Hugging Face,
   MIT licensed) that specifically emulates JARVIS from the Marvel movies,
   now used as the PRIMARY voice, loaded once at import from
   voices/jarvis-high.onnx. Piper is a fully local/offline neural TTS
   engine -- unlike edge-tts, synthesizing speech never leaves the PC, so
   this is also a genuine win for the original "local is safer" preference
   and removes a network round-trip from every single reply. If the model
   file isn't present or fails to load, Jarvis quietly falls back to
   edge-tts, then pyttsx3, in that order -- it should never go silent
   just because the best voice isn't available.

3. "if u hear me talking stop talking be smart and make real choices" --
   real barge-in. While Jarvis is speaking, a background thread watches
   raw mic input (via pyaudio directly, not sr.Microphone() -- that blocks
   for a whole utterance rather than giving live per-chunk energy) for
   sustained loud audio and calls pygame.mixer.music.stop() the instant
   it's detected. speak() returns True when this happened, so main.py's
   session loop can skip straight to listening for what the user is
   already saying instead of waiting for a fresh utterance from silence.

HONESTY NOTE: the Piper Python API used below (PiperVoice.load /
.synthesize_wav) is written from current documentation, not verified
against a real installed piper-tts package or real audio hardware in this
environment -- there's no audio device here to test against. If loading
or synthesis raises on your machine, that's very likely an API-shape
mismatch with whatever piper-tts version pip installs, not a logic bug --
check the actual exception message (it's printed and logged) and this is
the first place to look. edge-tts's latency and the barge-in RMS threshold
below are similarly unverified against real hardware -- BARGE_IN_RMS_THRESHOLD
is a starting guess; if it triggers on Jarvis's own voice leaking back into
the mic, or doesn't trigger promptly on yours, tune the constant below and
restart. There's no acoustic echo cancellation here (single mic/speaker,
no headset assumption) -- wearing headphones sidesteps the false-trigger
risk entirely.
"""

import asyncio
import os
import re
import sys
import tempfile
import threading
import time
import uuid
import wave
from pathlib import Path

import numpy as np
import pyaudio
import pygame
import speech_recognition as sr

_recognizer = sr.Recognizer()
# 2026-07-11 (blueprint Block 5 -- "silence timeout / don't cut me off"):
# how long a natural pause is allowed before a phrase is treated as finished.
# The SpeechRecognition default (0.8s) clips people who pause mid-thought;
# ~1.1s gives room to breathe without feeling laggy. non_speaking_duration
# must stay <= pause_threshold (it's the audio kept on each end).
_recognizer.pause_threshold = float(os.getenv("VOICE_PAUSE_SECONDS", "0.8"))
_recognizer.non_speaking_duration = min(0.5, _recognizer.pause_threshold)

# 2026-07-10: added "hey jar"/"hey jarv" -- log showed Google STT repeatedly
# cutting the name short ('hey jar' twice in a row) while the user was
# clearly calling, costing several attempts per wake. Substring match means
# these also cover the full phrase; requiring the leading "hey" keeps the
# short forms from false-triggering on ordinary words containing "jar".
# 2026-07-15 bug fix: bare "jarvis" was in this substring list, so ANY
# sentence merely mentioning Jarvis woke it (e.g. talking to someone else
# about it). "jarvis" alone still works, but only as an exact utterance --
# see _is_wake_phrase below.
WAKE_PHRASES = ["hey jarvis", "hey, jarvis", "hey jarv", "hey jar"]
_EXACT_WAKE_WORDS = ("jarvis", "jarvis?", "jarvis.")


def _is_wake_phrase(heard: str) -> bool:
    if any(phrase in heard for phrase in WAKE_PHRASES):
        return True
    return heard.strip() in _EXACT_WAKE_WORDS

TTS_VOICE = "en-GB-RyanNeural"  # edge-tts fallback voice -- used only if Piper isn't available
_TMP_DIR = Path(tempfile.gettempdir()) / "jarvis-v1-voice"
_TMP_DIR.mkdir(parents=True, exist_ok=True)


def _tmp_dir() -> Path:
    """The voice scratch folder, recreated if Windows' temp cleanup removed it.
    2026-11-11 (live log): Storage Sense emptied %TEMP% while Jarvis ran, and
    every voice -- Piper, edge-tts, streaming -- failed with 'No such file'."""
    _TMP_DIR.mkdir(parents=True, exist_ok=True)
    return _TMP_DIR
_last_speak_audio: Path | None = None  # tracks the previous utterance's file, for best-effort cleanup

_VOICES_DIR = Path(__file__).parent / "voices"
PIPER_MODEL_PATH = _VOICES_DIR / "jarvis-high.onnx"  # the actual trained JARVIS voice model

BARGE_IN_RMS_THRESHOLD = 1800  # int16 RMS above which a frame counts as "user talking" -- UNVERIFIED, tune on real hardware
BARGE_IN_SUSTAIN_FRAMES = 4  # consecutive above-threshold ~64ms frames required (debounces single loud pops/clicks)
_MIC_RATE = 16000
_MIC_CHUNK = 1024

# 2026-07-10 fix: on a machine with no audio output device, mixer.init()
# raises at import time and takes the whole app down before anything runs.
# Playback attempts will fail gracefully into _speak_fallback instead.
try:
    pygame.mixer.init()
except Exception as _mixer_err:
    print(f"[voice] Couldn't initialize audio playback ({_mixer_err}) -- spoken replies will use the fallback voice.")
_pa_instance = None  # lazily constructed -- opening PyAudio at import time would crash on any machine with no audio device at all

# Piper is loaded ONCE here, not per-reply -- reloading a 100+ MB model on
# every single utterance would be far slower than edge-tts's network call,
# defeating the point of going local. A load failure (missing package,
# missing/corrupt model file, API mismatch) is handled quietly -- Jarvis
# just uses edge-tts instead, logged so it's diagnosable, never crashing.
_piper_voice = None
if PIPER_MODEL_PATH.exists():
    try:
        from piper import PiperVoice
        _piper_voice = PiperVoice.load(str(PIPER_MODEL_PATH))
        print(f"[voice] Loaded the local JARVIS voice model from {PIPER_MODEL_PATH} -- available offline (VOICE_PRIMARY in .env decides which voice speaks first; default is the edge neural voice).")
    except Exception as e:
        print(f"[voice] Couldn't load the Piper JARVIS voice model ({e}) -- falling back to edge-tts.")
        _piper_voice = None
else:
    print(f"[voice] No local JARVIS voice model at {PIPER_MODEL_PATH} -- using edge-tts instead.")


def _get_pyaudio() -> pyaudio.PyAudio:
    global _pa_instance
    if _pa_instance is None:
        _pa_instance = pyaudio.PyAudio()
    return _pa_instance


class _BargeInMonitor:
    """Runs on a background thread for as long as Jarvis is speaking.
    Stops playback and sets .triggered the moment it hears sustained loud
    input on the mic."""

    def __init__(self):
        self.triggered = False
        self._stop_requested = False
        self._thread: threading.Thread | None = None
        # Streamed replies play several clips back to back; while `hold` is
        # set the monitor keeps listening in the gaps between clips.
        self.hold = False

    def start(self) -> None:
        self._stop_requested = False
        self.triggered = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_requested = True
        if self._thread is not None:
            self._thread.join(timeout=1.0)

    def _run(self) -> None:
        try:
            pa = _get_pyaudio()
            stream = pa.open(
                format=pyaudio.paInt16, channels=1, rate=_MIC_RATE,
                input=True, frames_per_buffer=_MIC_CHUNK,
            )
        except Exception as e:
            print(f"[voice] Barge-in monitor couldn't open the mic ({e}) -- barge-in disabled for this reply.")
            return

        loud_streak = 0
        try:
            while not self._stop_requested and (self.hold or pygame.mixer.music.get_busy()):
                try:
                    data = stream.read(_MIC_CHUNK, exception_on_overflow=False)
                except Exception:
                    break
                samples = np.frombuffer(data, dtype=np.int16)
                rms = float(np.sqrt(np.mean(samples.astype(np.float64) ** 2))) if samples.size else 0.0
                if rms > BARGE_IN_RMS_THRESHOLD:
                    loud_streak += 1
                else:
                    loud_streak = 0
                if loud_streak >= BARGE_IN_SUSTAIN_FRAMES:
                    self.triggered = True
                    pygame.mixer.music.stop()
                    break
        finally:
            stream.stop_stream()
            stream.close()


# ── speech cleanup ───────────────────────────────────────────────────────
# 2026-07-11 ("make it talk exactly like the real jarvis"): three concrete
# complaints, all fixed here so they apply to EVERY spoken line no matter
# which model or tool produced it (belt-and-suspenders alongside the system-
# prompt guidance that tells the model not to emit these in the first place):
#   1. It literally said the word "asterisk" -- caused by the model emitting
#      markdown like *this* or **bold**; text-to-speech reads the * aloud.
#   2. It read out full file locations ("saved to C:\\Users\\...\\notes.txt")
#      when a human would just say "notes.txt".
#   3. General markdown / list / code noise that sounds robotic read aloud.
# The ORIGINAL text is still what gets printed and shown in the UI log --
# only the audio is cleaned, so nothing visual is lost.

_WIN_PATH_RE = re.compile(r'(?:[A-Za-z]:\\|\\\\)[^\s"\'<>|)\]]+')
_UNIX_PATH_RE = re.compile(r'(?<![\w.])(?:~|\.{0,2})?/[\w.\-]+(?:/[\w.\-]+)+/?')
_MD_LINK_RE = re.compile(r'\[([^\]]+)\]\((?:[^)]+)\)')
_EMPHASIS_UNDERSCORE_RE = re.compile(r'(?<!\w)_([^_\n]+)_(?!\w)')


def _path_to_spoken(match: re.Match) -> str:
    """Collapses a filesystem path to just its final component, so Jarvis
    says the file/folder name a person would say instead of reading the
    whole location out like a serial number."""
    raw = match.group(0).rstrip('\\/')
    name = re.split(r'[\\/]', raw)[-1]
    return name or raw


# 2026-07-17 ("no grammar"): things TTS engines read wrong verbatim.
# Expanded to plain words BEFORE synthesis so both voices say them properly.
_TTS_REPLACEMENTS = (
    (re.compile(r"\be\.g\.", re.IGNORECASE), "for example"),
    (re.compile(r"\bi\.e\.", re.IGNORECASE), "that is"),
    (re.compile(r"\betc\.", re.IGNORECASE), "et cetera"),
    (re.compile(r"\bvs\.?\b", re.IGNORECASE), "versus"),
    (re.compile(r"\bapprox\.", re.IGNORECASE), "approximately"),
    (re.compile(r"(\d)\s*%"), r"\1 percent"),
    (re.compile(r"\s&\s"), " and "),
    (re.compile(r"(\d)\s*°"), r"\1 degrees"),
    (re.compile(r"\bGB\b"), "gigabytes"),
    (re.compile(r"\bMB\b"), "megabytes"),
    (re.compile(r"\bkm/h\b"), "kilometers per hour"),
    (re.compile(r"\bmph\b"), "miles per hour"),
)


def _sanitize_for_speech(text: str) -> str:
    """Strips anything that sounds wrong read aloud: markdown markers (so
    '*' is never spoken as 'asterisk'), code fences/backticks, list bullets,
    heading/blockquote markers, and full file paths (reduced to the bare
    file name). Purely for the text-to-speech layer -- the on-screen text
    keeps its original formatting."""
    if not text:
        return text
    s = text
    s = re.sub(r'```[\s\S]*?```', ' ', s)            # fenced code blocks -> drop entirely
    s = _MD_LINK_RE.sub(r'\1', s)                    # [label](url) -> label
    s = _WIN_PATH_RE.sub(_path_to_spoken, s)         # C:\a\b\notes.txt -> notes.txt
    s = _UNIX_PATH_RE.sub(_path_to_spoken, s)        # /home/x/notes.txt -> notes.txt
    s = s.replace('`', '')                           # inline code ticks
    s = s.replace('*', '')                           # bold/italic/bullets: the "asterisk" bug
    s = _EMPHASIS_UNDERSCORE_RE.sub(r'\1', s)        # _emphasis_ -> emphasis (keeps snake_case)
    s = re.sub(r'~~(.+?)~~', r'\1', s)               # strikethrough
    s = re.sub(r'^\s{0,3}#{1,6}\s+', '', s, flags=re.MULTILINE)   # # headings
    s = re.sub(r'^\s{0,3}>\s?', '', s, flags=re.MULTILINE)        # > blockquotes
    s = re.sub(r'^\s{0,3}[-•]\s+', '', s, flags=re.MULTILINE)     # - / • bullets
    s = re.sub(r'[ \t]{2,}', ' ', s)                 # tidy runs of spaces
    s = re.sub(r'\n{3,}', '\n\n', s)                 # tidy blank-line runs
    for pattern, replacement in _TTS_REPLACEMENTS:   # e.g. -> for example, % -> percent...
        s = pattern.sub(replacement, s)
    return s.strip()


def speak(text: str) -> bool:
    """Speaks text out loud. Returns True if the user interrupted
    (barge-in) partway through, False if it finished normally or the
    synthesis/playback failed outright."""
    print(f"Jarvis: {text}")
    if not text.strip():
        return False
    # Clean the text for the voice only -- printed/UI text above stays as-is.
    text = _sanitize_for_speech(text)
    if not text:
        return False

    # 2026-07-15 bug fix (log-verified 07-14 20:21 "mixer not initialized"):
    # when pygame's mixer never initialized (no output device at startup) or
    # died, every reply still paid full Piper/edge-tts synthesis, THEN failed
    # playback, THEN fell back to pyttsx3 -- slow twice over. Check playback
    # up front: try one re-init (a device may have appeared since startup),
    # otherwise go straight to the fallback voice without wasted synthesis.
    if pygame.mixer.get_init() is None:
        try:
            pygame.mixer.init()
        except Exception as e:
            print(f"[voice] Audio playback unavailable ({e}) -- using the fallback voice.")
            return _speak_fallback(text)

    # 2026-07-10 bug fix (still applies here): every call must write to a
    # FRESH, unique filename -- on Windows, pygame's SDL_mixer keeps a lock
    # on a loaded audio file even after playback finishes, until a
    # *different* file is loaded. Reusing one fixed path made every reply
    # after the first silently fail to synthesize.
    global _last_speak_audio
    audio_path = None

    # 2026-07-15 ("make it sound like a human"): voice order is configurable.
    # Default primary is edge-tts en-GB-RyanNeural -- a neural voice with
    # real grammar-aware prosody (commas breathe, questions lift, sentences
    # land), which is the single biggest jump in how human JARVIS sounds.
    # The local Piper JARVIS-timbre voice is the offline fallback (or set
    # VOICE_PRIMARY=piper in .env to flip the order back).
    try:
        import config as _config
        edge_first = getattr(_config, "VOICE_PRIMARY", "edge") != "piper"
    except Exception:
        edge_first = True

    if edge_first:
        mp3_path = _tmp_dir() / f"speak-{uuid.uuid4().hex}.mp3"
        try:
            communicate_and_save(text, mp3_path)
            audio_path = mp3_path
        except Exception as e:
            print(f"[voice] edge-tts synthesis failed ({e}) -- trying the local Piper voice.")

    # 2026-10-23 latency: stream multi-sentence Piper replies -- start
    # playing sentence 1 while the rest are still being synthesized, so the
    # first word lands after ONE sentence of synthesis instead of the whole
    # reply. Returns None if streaming couldn't start (falls through below).
    if not edge_first and _piper_voice is not None and _STREAM_TTS:
        sentences = [x.strip() for x in _SENTENCE_SPLIT_RE.split(text) if x.strip()]
        if len(sentences) > 1:
            streamed = _speak_piper_streamed(sentences)
            if streamed is not None:
                return streamed

    # Piper -- the local JARVIS-timbre voice (primary when VOICE_PRIMARY=piper,
    # otherwise the offline fallback), with paced/emotion-colored delivery.
    if audio_path is None and _piper_voice is not None:
        wav_path = _tmp_dir() / f"speak-{uuid.uuid4().hex}.wav"
        if _piper_synthesize(text, wav_path):
            audio_path = wav_path

    # edge-tts as the fallback when Piper was primary (or Piper failed too).
    if audio_path is None and not edge_first:
        mp3_path = _tmp_dir() / f"speak-{uuid.uuid4().hex}.mp3"
        try:
            communicate_and_save(text, mp3_path)
            audio_path = mp3_path
        except Exception as e:
            print(f"[voice] edge-tts synthesis failed ({e}) -- falling back to offline Windows voice.")
            return _speak_fallback(text)

    if audio_path is None:
        return _speak_fallback(text)

    monitor = _BargeInMonitor()
    try:
        pygame.mixer.music.load(str(audio_path))
        pygame.mixer.music.play()
        monitor.start()
        while pygame.mixer.music.get_busy():
            time.sleep(0.05)
    except Exception as e:
        print(f"[voice] Playback failed ({e}) -- falling back to offline Windows voice.")
        monitor.stop()
        return _speak_fallback(text)
    finally:
        monitor.stop()
        # Best-effort cleanup of the PREVIOUS file (not this one -- pygame
        # still has *this* one locked until the next call loads a new file,
        # same issue as above). Failure here is harmless -- OS temp-dir
        # cleanup will get it eventually.
        if _last_speak_audio is not None:
            try:
                _last_speak_audio.unlink(missing_ok=True)
            except Exception:
                pass
        _last_speak_audio = audio_path

    return monitor.triggered


_STOP_STREAM = threading.Event()  # set by stop_speaking() to end a streamed reply
_STREAM_TTS = os.getenv("VOICE_STREAM", "on").strip().lower() not in ("0", "off", "false", "no")


def _synth_piece(sentence: str) -> tuple[Path, float] | None:
    """One sentence -> polished wav with its mood's tempo; None on failure."""
    if sentence and sentence[-1] not in ".!?":
        sentence += "."
    length_scale, noise_scale, pause_after = _MOODS[_classify_mood(sentence)]
    piece = _tmp_dir() / f"stream-{uuid.uuid4().hex}.wav"
    try:
        with wave.open(str(piece), "wb") as wav_file:
            _piper_call(sentence, wav_file, length_scale, noise_scale)
        if not (piece.exists() and piece.stat().st_size > 0):
            return None
        _polish_wav(piece)
        return piece, pause_after
    except Exception as e:
        print(f"[voice] Streamed synthesis failed on a sentence ({e}).")
        return None


def _speak_piper_streamed(sentences: list[str]) -> bool | None:
    """Plays sentence N while sentence N+1 is synthesized on a worker thread.
    Returns the barge-in flag like speak(), or None if even the first
    sentence couldn't be synthesized (caller falls back to the normal path)."""
    import queue

    global _last_speak_audio
    sentences = sentences[:_PIPER_MAX_PIECES]
    first = _synth_piece(sentences[0])
    if first is None:
        return None

    ready: "queue.Queue[tuple[Path, float] | None]" = queue.Queue()
    ready.put(first)
    cancelled = threading.Event()
    _STOP_STREAM.clear()

    def _producer():
        for sentence in sentences[1:]:
            if cancelled.is_set():
                break
            piece = _synth_piece(sentence)
            if piece is not None:
                ready.put(piece)
        ready.put(None)  # end of reply

    threading.Thread(target=_producer, daemon=True).start()

    monitor = _BargeInMonitor()
    monitor.hold = True
    played: list[Path] = []
    started = False
    try:
        while True:
            try:
                item = ready.get(timeout=15)
            except queue.Empty:
                break
            if item is None or monitor.triggered or _STOP_STREAM.is_set():
                break
            piece, pause_after = item
            pygame.mixer.music.load(str(piece))
            pygame.mixer.music.play()
            played.append(piece)
            if not started:
                monitor.start()
                started = True
            while pygame.mixer.music.get_busy() and not monitor.triggered:
                time.sleep(0.02)
            if monitor.triggered or _STOP_STREAM.is_set():
                break
            # the breath between sentences (only if more audio follows)
            deadline = time.time() + pause_after
            while time.time() < deadline and not monitor.triggered:
                time.sleep(0.02)
    except Exception as e:
        print(f"[voice] Streamed playback failed ({e}).")
    finally:
        cancelled.set()
        monitor.hold = False
        monitor.stop()
        # pygame keeps the LAST loaded file locked; delete the others now
        # and that one on the next reply (same rule as speak()).
        stale = played[:-1] + ([_last_speak_audio] if _last_speak_audio else [])
        for path in stale:
            try:
                path.unlink(missing_ok=True)
            except Exception:
                pass
        if played:
            _last_speak_audio = played[-1]
        # drain anything synthesized but never played
        while True:
            try:
                left = ready.get_nowait()
            except Exception:
                break
            if left:
                try:
                    left[0].unlink(missing_ok=True)
                except Exception:
                    pass
    return monitor.triggered


def stop_speaking() -> None:
    """Immediately stop active audio playback for emergency-stop handling."""
    _STOP_STREAM.set()
    try:
        pygame.mixer.music.stop()
    except Exception:
        pass


# ── Piper delivery tuning -- 2026-07-15 ("it speaks so bad... continuously
# reading all the words" / "add some emotion"). Piper's prosody is flat when
# it's handed a whole reply as one blob: it rushes sentence boundaries and
# ignores the pause a human (or Bettany's JARVIS) would take. Three fixes:
#   1. Per-sentence synthesis, joined with a real silence gap, so every
#      sentence lands and breathes before the next begins.
#   2. length_scale slightly above 1.0 -- marginally slower, more measured
#      delivery (passed only if the installed piper API accepts it).
#   3. EMOTION COLORING: each sentence's mood is classified from its text
#      and mapped to Piper's delivery knobs -- length_scale (tempo) and
#      noise_scale (expressive variation) -- plus the pause that follows it.
#      Apologies slow down and soften, alerts snap faster, questions lift,
#      confirmations are brisk. It's heuristic (Piper has no true emotion
#      control), but per-sentence it reads as genuine mood shifts.
# Split ONLY on real sentence enders -- ;: chopped lines like "CPU load: 28%"
# into fake sentences with a pause in the middle (2026-07-15 self-review fix).
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_PIPER_PAUSE_SECONDS = 0.35   # neutral breath between sentences; tune to taste
_PIPER_LENGTH_SCALE = 1.08    # neutral tempo: >1.0 = slower/more deliberate
_PIPER_NOISE_SCALE = 0.667    # neutral expressiveness (Piper's default)
_PIPER_MAX_PIECES = 12        # bound synthesis calls on very long replies

# mood -> (length_scale, noise_scale, pause_after_seconds)
_MOODS = {
    "neutral":  (1.08, 0.667, 0.35),
    "brisk":    (0.98, 0.667, 0.28),  # confirmations: "Done." "Playing."
    "somber":   (1.18, 0.55, 0.55),   # apologies, failures, bad news
    "alert":    (0.94, 0.80, 0.25),   # warnings, urgency
    "question": (1.03, 0.75, 0.42),   # rising engagement
    "wry":      (1.00, 0.78, 0.45),   # the dry-wit beat: quicker, then a pause
}

_SOMBER_RE = re.compile(
    r"\b(sorry|apolog|afraid|unfortunately|couldn'?t|can'?t|failed|didn'?t"
    r"|regret|unable|problem|wrong)\b", re.IGNORECASE)
_ALERT_RE = re.compile(
    r"\b(warning|careful|urgent|immediately|critical|battery|overheat"
    r"|stop|alert|now)\b", re.IGNORECASE)
_BRISK_RE = re.compile(
    r"^(done|playing|closed|opened|stopped|silenced|cleared|gone|ready"
    r"|on it|it'?s up|understood|of course|certainly|noted)\b", re.IGNORECASE)
_WRY_RE = re.compile(
    r"\b(sir|impressive|rather|perhaps|dare say|suppose|legendary"
    r"|heroic|obligingly|resolve)\b", re.IGNORECASE)


def _classify_mood(sentence: str) -> str:
    s = sentence.strip()
    if s.endswith("?"):
        return "question"
    if _BRISK_RE.search(s) and len(s) < 40:
        return "brisk"
    if _SOMBER_RE.search(s):
        return "somber"
    if _ALERT_RE.search(s):
        return "alert"
    if _WRY_RE.search(s):
        return "wry"
    return "neutral"


def _piper_call(text: str, wav_file, length_scale: float = _PIPER_LENGTH_SCALE,
                noise_scale: float = _PIPER_NOISE_SCALE) -> None:
    """One Piper synthesis, trying API shapes from newest to oldest so the
    pacing/emotion settings apply wherever the installed version allows."""
    try:
        from piper import SynthesisConfig  # newer piper-tts (1.3+)

        _piper_voice.synthesize_wav(
            text, wav_file,
            syn_config=SynthesisConfig(length_scale=length_scale, noise_scale=noise_scale),
        )
        return
    except Exception:
        pass
    if hasattr(_piper_voice, "synthesize_wav"):
        _piper_voice.synthesize_wav(text, wav_file)
        return
    try:
        _piper_voice.synthesize(text, wav_file, length_scale=length_scale, noise_scale=noise_scale)
    except TypeError:
        _piper_voice.synthesize(text, wav_file)


_FFMPEG_PATH = Path(__file__).parent / "ffmpeg.exe"  # bundled in the project root


def _polish_wav(wav_path: Path) -> Path:
    """2026-07-17 ("hurt my ears"): a fast mastering pass on Piper's output
    using the bundled ffmpeg -- rumble cut, gentle compression so quiet and
    loud syllables even out, a high-shelf cut to soften the synthetic
    sibilance that causes ear fatigue, and loudness normalization. ~100ms of
    local work. Returns the polished file, or the original untouched on any
    failure (missing ffmpeg, odd wav, timeout)."""
    import subprocess

    ffmpeg = str(_FFMPEG_PATH) if _FFMPEG_PATH.exists() else "ffmpeg"
    try:
        with wave.open(str(wav_path), "rb") as reader:
            rate = reader.getframerate()
        polished = wav_path.with_name(wav_path.stem + "-polished.wav")
        result = subprocess.run(
            [
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(wav_path),
                "-af",
                "highpass=f=70,"
                "acompressor=threshold=-20dB:ratio=2.5:attack=8:release=140,"
                "highshelf=f=7000:g=-3.5,"
                "loudnorm=I=-16:TP=-1.5:LRA=9",
                "-ar", str(rate),
                str(polished),
            ],
            capture_output=True, timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode == 0 and polished.exists() and polished.stat().st_size > 0:
            # Swap the polished audio in under the ORIGINAL name so callers'
            # path stays valid.
            wav_path.unlink(missing_ok=True)
            polished.rename(wav_path)
            return wav_path
    except Exception as e:
        print(f"[voice] Audio polish skipped ({e}).")
    return wav_path


def _piper_synthesize_paced(sentences: list[str], wav_path: Path) -> bool:
    """Synthesizes each sentence separately -- with its mood's tempo and
    expressiveness -- and joins them with mood-sized silences, so replies
    have natural rhythm and audible emotional shifts. Returns False on any
    failure so the caller can fall back to single-shot synthesis."""
    pieces: list[tuple[Path, float]] = []  # (file, pause_after_seconds)
    try:
        for sentence in sentences[:_PIPER_MAX_PIECES]:
            # Piper's prosody collapses on unpunctuated fragments -- make
            # sure every piece ends with a real sentence ender (2026-07-17).
            if sentence and sentence[-1] not in ".!?":
                sentence = sentence + "."
            length_scale, noise_scale, pause_after = _MOODS[_classify_mood(sentence)]
            piece = _tmp_dir() / f"piece-{uuid.uuid4().hex}.wav"
            with wave.open(str(piece), "wb") as wav_file:
                _piper_call(sentence, wav_file, length_scale, noise_scale)
            if not (piece.exists() and piece.stat().st_size > 0):
                return False
            pieces.append((piece, pause_after))
        params = None
        frames: list[tuple[bytes, float]] = []
        for piece, pause_after in pieces:
            with wave.open(str(piece), "rb") as reader:
                if params is None:
                    params = reader.getparams()
                frames.append((reader.readframes(reader.getnframes()), pause_after))
        if params is None:
            return False
        frame_bytes = params.sampwidth * params.nchannels
        with wave.open(str(wav_path), "wb") as writer:
            writer.setparams(params)
            for index, (chunk, pause_after) in enumerate(frames):
                writer.writeframes(chunk)
                if index < len(frames) - 1:
                    # whole frames of silence -- byte-aligned for any width/channels
                    writer.writeframes(b"\x00" * (int(params.framerate * pause_after) * frame_bytes))
        return wav_path.exists() and wav_path.stat().st_size > 0
    except Exception as e:
        print(f"[voice] Paced synthesis failed ({e}) -- trying single-shot instead.")
        return False
    finally:
        for piece, _pause in pieces:
            try:
                piece.unlink(missing_ok=True)
            except Exception:
                pass


def _piper_synthesize(text: str, wav_path: Path) -> bool:
    """Synthesizes `text` with the locally-loaded Piper JARVIS voice into a
    WAV file. Returns False (never raises) on any failure so speak() can
    cleanly fall through to edge-tts -- a problem with Piper on one line
    should never take down the whole reply."""
    try:
        sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(text) if s.strip()]
        if len(sentences) > 1 and _piper_synthesize_paced(sentences, wav_path):
            _polish_wav(wav_path)  # mastering pass (no-op on any failure)
            return True
        with wave.open(str(wav_path), "wb") as wav_file:
            _piper_call(text, wav_file)
        if wav_path.exists() and wav_path.stat().st_size > 0:
            _polish_wav(wav_path)
            return True
        return False
    except Exception as e:
        print(f"[voice] Piper synthesis failed ({e}) -- using edge-tts for this reply instead.")
        return False


_EDGE_TTS_TIMEOUT_SECONDS = 4.0  # 2026-07-17: cap the network voice's cost


def communicate_and_save(text: str, mp3_path: Path) -> None:
    """Synthesizes `text` via edge-tts and saves it to mp3_path. A small
    wrapper so speak() doesn't need to know asyncio details.
    2026-07-17 latency fix: bounded by a hard timeout -- edge-tts is a
    NETWORK call, and on a slow day it was stalling every single reply.
    On timeout this raises, and speak() falls straight through to the
    local Piper voice, so a bad connection costs at most ~4s once instead
    of stalling the whole conversation."""
    async def _run():
        import edge_tts
        communicate = edge_tts.Communicate(text, voice=TTS_VOICE)
        await asyncio.wait_for(communicate.save(str(mp3_path)), timeout=_EDGE_TTS_TIMEOUT_SECONDS)

    asyncio.run(_run())


def _speak_fallback(text: str) -> bool:
    """pyttsx3/SAPI fallback -- used only if edge-tts can't reach the
    network or pygame playback fails. No barge-in support on this path
    (pyttsx3 can't be interrupted cleanly), but Jarvis still says
    something instead of going silent. A brand-new engine per call is
    deliberate -- reusing one pyttsx3 engine across multiple
    runAndWait() calls is a known Windows bug that makes it go silent
    after the first sentence."""
    try:
        import pyttsx3
        engine = pyttsx3.init()
        engine.setProperty("rate", 175)
        engine.say(text)
        engine.runAndWait()
        engine.stop()
    except Exception as e:
        print(f"[voice] Fallback text-to-speech also failed: {e}")
    return False


def listen_raw(timeout=None, phrase_time_limit=8) -> str:
    """Listens on the microphone once and returns recognized text, or '' if
    nothing was understood or the timeout was hit."""
    with sr.Microphone() as source:
        _recognizer.adjust_for_ambient_noise(source, duration=0.4)
        try:
            audio = _recognizer.listen(
                source, timeout=timeout, phrase_time_limit=phrase_time_limit
            )
        except sr.WaitTimeoutError:
            return ""
    # 2026-07-21 (audit #4): local Whisper for accent-robust, offline STT when
    # selected + installed. Falls through to Google on any miss. config.STT_ENGINE
    # "auto" (default) uses Whisper if installed, "whisper" forces it, "google"
    # keeps the old path.
    try:
        import config
        engine = getattr(config, "STT_ENGINE", "auto")
    except Exception:
        engine = "auto"
    if engine in ("auto", "groq", "cloud"):
        try:
            import stt_groq
            text = stt_groq.transcribe_wav_bytes(audio.get_wav_data())
            if text is not None:
                return text  # '' = Groq heard silence; don't second-guess it
        except Exception as e:
            print(f"[voice] Cloud STT error ({e}) -- using local recognition.")
    if engine in ("auto", "whisper", "groq", "cloud"):
        try:
            import stt_whisper
            if stt_whisper.available():
                text = stt_whisper.transcribe_wav_bytes(audio.get_wav_data())
                if text:
                    return text
                if engine == "whisper":
                    return ""  # forced Whisper, but it caught nothing -> silence
        except Exception as e:
            print(f"[voice] Whisper STT error ({e}) -- falling back to Google.")
    try:
        return _recognizer.recognize_google(audio).lower()
    except sr.UnknownValueError:
        return ""
    except Exception as e:
        # 2026-07-10 fix (log-verified crash at 19:18 today): a network blip
        # during recognize_google() raised a raw urllib URLError that
        # (sr.UnknownValueError, sr.RequestError) didn't cover, which killed
        # the whole jarvis_loop thread -- Jarvis went permanently deaf until
        # manually restarted, with the window still up. ANY recognition
        # failure is just "didn't catch that": treat it as silence and keep
        # the loop alive. (OSError from sr.Microphone() above deliberately
        # still propagates -- main.py catches it for the typed-input
        # fallback.)
        print(f"[voice] Speech recognition failed ({e}) -- treating it as silence.")
        return ""


# ── offline wake word (2026-10-08, ROADMAP 1.1) ─────────────────────────
# The STT-polling loop below records a 4-second clip every ~5 s and sends it
# to a recognizer all day: slow, quota-hungry, and (with Google STT) a privacy
# leak. openWakeWord ships a pretrained "hey jarvis" model that runs on the CPU
# in a few ms per 80 ms frame, fully offline, and only then wakes the real STT.
# Install: venv\Scripts\pip install openwakeword onnxruntime
# The first run downloads the small model files once; after that it's offline.
# Anything missing or failing -> the old loop, exactly as before.
_OWW_CHUNK = 1280  # 80 ms at 16 kHz -- the frame size openWakeWord expects
_oww_model = None
_oww_failed = False


def _load_wake_model():
    global _oww_model, _oww_failed
    if _oww_model is not None or _oww_failed:
        return _oww_model
    try:
        import openwakeword
        from openwakeword.model import Model
        try:
            openwakeword.utils.download_models(model_names=["hey_jarvis"])
        except TypeError:
            openwakeword.utils.download_models()
        except Exception as e:
            print(f"[voice] openWakeWord model download skipped ({e}) -- using cached files if any.")
        _oww_model = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        print("[voice] Offline wake word ready (openWakeWord 'hey jarvis').")
    except Exception as e:
        _oww_failed = True
        print(f"[voice] Offline wake word unavailable ({e}) -- using the speech-recognition wake loop.")
    return _oww_model


def _wake_threshold() -> float:
    try:
        import config
        return float(getattr(config, "WAKE_THRESHOLD", 0.5))
    except Exception:
        return 0.5


def _game_threshold(base: float) -> float:
    """2026-11-14 (live log): mid-Valorant, game audio / voice chat woke Jarvis,
    which then answered teammates. While a game runs, be much stricter."""
    try:
        import game_mode
        if game_mode.active():
            return max(base, float(os.getenv("WAKE_THRESHOLD_GAMING", "0.85")))
    except Exception:
        pass
    return base


# 2026-12-03 (live log): the TV and family conversations triggered "Hey
# Jarvis" at 0.9+ confidence late at night (00:16, 00:53, 23:03, 23:25...), and
# Jarvis then chatted back in Hindi, Spanish and Italian -- and read a "Good
# morning" briefing at midnight. openWakeWord only matches a sound pattern, so
# each detection is now double-checked: the last ~2 s of audio go to Whisper,
# and if it clearly didn't hear "Jarvis" the wake is ignored. If the check
# can't run (offline, slow), the wake is trusted, as before.
_WAKE_HEARD_RE = re.compile(r"\b(jarv\w*|jerv\w*|jarb\w*|jav\w*is|garv\w*|charv\w*|travis|jar\s?vis|service)\b")


def _confirm_wake(chunks) -> bool:
    if os.getenv("WAKE_VERIFY", "on").lower() in ("off", "0", "false"):
        return True
    try:
        import io
        import stt_groq
        if not stt_groq.available():
            return True
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(_MIC_RATE)
            w.writeframes(b"".join(chunks))
        text = stt_groq.transcribe_wav_bytes(buf.getvalue(), prompt="", timeout=1.5, park_on_error=False)
    except Exception:
        return True
    if text is None:
        return True  # couldn't check -- trust the detector
    if _WAKE_HEARD_RE.search(text.lower()):
        return True
    print(f"[voice] Wake word ignored -- the double-check heard {text[:60]!r}.")
    return False


def _wait_for_wake_word_offline() -> bool:
    """Blocks until openWakeWord hears "hey jarvis". Returns False (without
    blocking) if the engine or the mic can't be used, so the caller falls
    back to the old loop."""
    try:
        import config
        engine = getattr(config, "WAKE_ENGINE", "auto")
    except Exception:
        engine = "auto"
    if engine == "stt":
        return False
    model = _load_wake_model()
    if model is None:
        return False
    try:
        pa = _get_pyaudio()
        stream = pa.open(
            format=pyaudio.paInt16, channels=1, rate=_MIC_RATE,
            input=True, frames_per_buffer=_OWW_CHUNK,
        )
    except Exception as e:
        print(f"[voice] Couldn't open the mic for the offline wake word ({e}).")
        return False
    threshold = _wake_threshold()
    print(f"Listening for the wake word: 'Hey Jarvis' (offline, threshold {threshold}) ...")
    try:
        model.reset()
    except Exception:
        pass
    import collections
    recent = collections.deque(maxlen=int(2.0 * _MIC_RATE / _OWW_CHUNK))  # ~2 s of audio
    try:
        while True:
            data = stream.read(_OWW_CHUNK, exception_on_overflow=False)
            recent.append(data)
            if _MANUAL_WAKE.is_set():
                _MANUAL_WAKE.clear()
                print("[voice] Woken from the UI.")
                return True
            scores = model.predict(np.frombuffer(data, dtype=np.int16))
            best = max(scores.values()) if scores else 0.0
            if best >= _game_threshold(threshold):
                print(f"[voice] Wake word detected offline (score {best:.2f}).")
                try:
                    model.reset()
                except Exception:
                    pass
                for _ in range(4):  # ~0.3 s more so the whole word is in the clip
                    recent.append(stream.read(_OWW_CHUNK, exception_on_overflow=False))
                if _confirm_wake(list(recent)):
                    return True
                recent.clear()
                continue
    except Exception as e:
        print(f"[voice] Offline wake word stopped ({e}) -- falling back for this wake.")
        return False
    finally:
        try:
            stream.stop_stream()
            stream.close()
        except Exception:
            pass


_MANUAL_WAKE = threading.Event()


def trigger_wake() -> None:
    """2026-11-07: the companion UI's mic button -- wake Jarvis without
    saying "Hey Jarvis"."""
    _MANUAL_WAKE.set()


def wait_for_wake_word() -> None:
    """Blocks until the wake word is heard. Falls back to typing if no
    microphone is available."""
    if _MANUAL_WAKE.is_set():
        _MANUAL_WAKE.clear()
        return
    if _wait_for_wake_word_offline():
        return
    print("Listening for the wake word: 'Hey Jarvis' ...")
    attempts = 0
    while True:
        attempts += 1
        # 2026-12-03 (live log): after one mic hiccup the offline wake word gave
        # up "for this wake" and the speech-to-text fallback ran for the rest of
        # the evening, transcribing every sound in the room ("hehehe", "check my
        # gmail"...). Go back to the light offline detector as soon as the mic
        # works again.
        if attempts % 3 == 0 and _oww_model is not None:
            if _wait_for_wake_word_offline():
                return
        try:
            heard = listen_raw(timeout=5, phrase_time_limit=4)
        except OSError:
            # 2026-11-23 (live log, twice): the headset dropped mid-game
            # ("Unanticipated host error"), and input() under pythonw raised
            # RuntimeError ("lost sys.stdin"), crashing the voice loop. With no
            # console there's nothing to type into: wait for the mic to return,
            # and go back to the offline wake word as soon as it does.
            if sys.stdin is None or not getattr(sys.stdin, "isatty", lambda: False)():
                if not getattr(wait_for_wake_word, "_mic_note", False):
                    print("[voice] Microphone unavailable -- waiting for it to come back "
                          "(the orb's mic button and typing still work).")
                    wait_for_wake_word._mic_note = True
                for _ in range(10):
                    if _MANUAL_WAKE.is_set():
                        _MANUAL_WAKE.clear()
                        return
                    time.sleep(1)
                if _wait_for_wake_word_offline():
                    wait_for_wake_word._mic_note = False
                    return
                continue
            print("No microphone detected. Type 'jarvis' and press Enter instead.")
            try:
                typed = input("> ").strip().lower()
            except (EOFError, RuntimeError):
                # 2026-07-15 bug fix: under pythonw there is no console, so
                # input() raises EOFError -- previously this killed the wake
                # loop thread. Sleep and retry (a mic may be plugged in later;
                # the shell's typed input keeps working meanwhile).
                time.sleep(5)
                continue
            if "jarvis" in typed:
                return
            continue
        # 2026-07-10: per-attempt visibility -- previously this loop was
        # completely silent between the one-time startup print and an
        # actual match, so there was no way to tell (short of a separate
        # diagnostic script) whether it was cycling and hearing nothing,
        # mishearing, or not listening at all. Only logs non-empty results
        # to avoid spamming the log every 5s during normal silence.
        if heard:
            print(f"[voice] Wake-word check heard: {heard!r}")
        if _is_wake_phrase(heard) or _MANUAL_WAKE.is_set():
            _MANUAL_WAKE.clear()
            return


def listen_command() -> str:
    speak("Yes?")
    return listen_raw(timeout=6, phrase_time_limit=12)


# 2026-10-08: remote confirmation. While a command from a remote channel
# (Telegram) is running, confirmations go to that channel instead of the
# speakers -- the person who asked is the one who must say yes. Set only for
# the duration of the remote command; everything else is unchanged.
_remote_confirmer = None
_remote_confirmer_lock = threading.Lock()


class remote_confirmation:
    """Context manager: route confirm() to ``asker(description) -> bool``."""

    def __init__(self, asker):
        self._asker = asker
        self._previous = None

    def __enter__(self):
        global _remote_confirmer
        with _remote_confirmer_lock:
            self._previous = _remote_confirmer
            _remote_confirmer = self._asker
        return self

    def __exit__(self, *exc):
        global _remote_confirmer
        with _remote_confirmer_lock:
            _remote_confirmer = self._previous
        return False


confirmation_denials = 0  # 2026-10-11: read by the gateway to log refusals as DENIED


def confirm(description: str) -> bool:
    """Speaks what Jarvis is about to do and listens for a spoken "yes"
    before proceeding. Falls back to typed input if no microphone is found.
    Shared by any tool that sends, creates, edits, or deletes something.
    """
    global confirmation_denials
    approved = _confirm(description)
    if not approved:
        confirmation_denials += 1
    return approved


def _confirm(description: str) -> bool:
    asker = _remote_confirmer
    if asker is not None:
        print(f"\n[Jarvis wants to (remote confirm)]: {description}")
        try:
            return bool(asker(description))
        except Exception as e:
            print(f"[voice] Remote confirmation failed ({e}) -- treating it as no.")
            return False
    print(f"\n[Jarvis wants to]: {description}")
    speak(f"{description} Say yes to confirm, or no to cancel.")
    try:
        answer = listen_raw(timeout=6, phrase_time_limit=5)
    except OSError:
        try:
            answer = input("No mic found — type 'yes' to allow, anything else to cancel: ").strip().lower()
        except EOFError:
            answer = ""  # no console either (pythonw) -- treat as declined
    print(f"Heard: {answer!r}" if answer else "Heard: (nothing)")
    # 2026-07-15 bug fix: this was `"yes" in answer`, a substring test that
    # accepted "eyes", "yesterday", or any misheard word containing "yes" as
    # confirmation for destructive actions (run_command, delete_file,
    # shutdown_pc). Require an actual affirmative WORD, and refuse if a
    # negative word is present anywhere ("no, not yes" must not confirm).
    if re.search(r"\b(no|nope|don'?t|cancel|stop|negative)\b", answer):
        return False
    return bool(re.search(r"\b(yes|yeah|yep|yup|confirm|affirmative|go ahead|do it)\b", answer))
