"""Talk to JARVIS from your phone over Telegram -- 2026-10-08.

The reel's step 8 ("your channels") and COMPARISON.md's "steal: a Telegram
channel". Free, no extra pip dependency (plain HTTPS long-polling via
requests), and off unless TELEGRAM_BOT_TOKEN is set.

SETUP (two minutes, free)
  1. In Telegram, message @BotFather -> /newbot -> pick a name. It gives you
     a token. Put it in .env as TELEGRAM_BOT_TOKEN=...
  2. Restart JARVIS and send your new bot any message. It replies with your
     numeric chat id. Put it in .env as TELEGRAM_OWNER_ID=... and restart.
  From then on, the bot answers ONLY you. Everyone else is ignored.

SAFETY -- the remote channel gets no new powers:
  - Every message goes through the same planner -> provider router -> agent
    gateway -> verification -> truthfulness guard path as a typed command.
  - Tools that normally ask "say yes to confirm" ask YOU in the chat instead
    (voice.remote_confirmation), and time out to NO after 90 seconds.
  - "stop" triggers the same emergency stop as the voice command / hotkey.
  - Messages from any chat id other than TELEGRAM_OWNER_ID are never acted on.
"""

from __future__ import annotations

import os
import queue
import re
import threading
import time

API = "https://api.telegram.org/bot{token}/{method}"
_MAX_MESSAGE = 3900  # Telegram's hard limit is 4096; leave room

_thread: threading.Thread | None = None
_stop = threading.Event()
_work_lock = threading.Lock()          # one remote command at a time
_confirm_lock = threading.Lock()
_pending_confirm: "queue.Queue[str] | None" = None
_http = None  # injectable for tests


_paired_owner = ""  # set by one-time pairing at runtime (also saved to .env)


def _settings() -> tuple[str, str]:
    try:
        import config
        return (getattr(config, "TELEGRAM_BOT_TOKEN", "") or "",
                str(getattr(config, "TELEGRAM_OWNER_ID", "") or "") or _paired_owner)
    except Exception:
        return "", _paired_owner


def _pair_code() -> str:
    import os
    return os.getenv("TELEGRAM_PAIR_CODE", "").strip()


def _save_owner(chat_id: str) -> None:
    """2026-10-08: one-time pairing. Write TELEGRAM_OWNER_ID into .env and
    remove the used TELEGRAM_PAIR_CODE line, so the code can't pair anyone
    else later."""
    global _paired_owner
    _paired_owner = chat_id
    import os
    from pathlib import Path
    env = Path(__file__).with_name(".env")
    try:
        lines = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
        lines = [l for l in lines if not l.startswith(("TELEGRAM_OWNER_ID=", "TELEGRAM_PAIR_CODE="))]
        lines.append(f"TELEGRAM_OWNER_ID={chat_id}")
        env.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception as exc:
        print(f"[telegram] Couldn't save the owner id to .env ({exc}); paired for this run only.")
    os.environ.pop("TELEGRAM_PAIR_CODE", None)


def enabled() -> bool:
    return bool(_settings()[0])


def _post(method: str, payload: dict, timeout: float = 15.0) -> dict:
    token, _ = _settings()
    http = _http
    if http is None:
        import requests
        http = requests
    response = http.post(API.format(token=token, method=method), json=payload, timeout=timeout)
    try:
        return response.json()
    except Exception:
        return {"ok": False}


def send(chat_id: str | int, text: str) -> bool:
    """Send text, split into Telegram-sized pieces. Never raises."""
    text = (text or "").strip() or "(no reply)"
    ok = True
    try:
        for start in range(0, len(text), _MAX_MESSAGE):
            result = _post("sendMessage", {"chat_id": chat_id, "text": text[start:start + _MAX_MESSAGE]})
            ok = ok and bool(result.get("ok"))
    except Exception as exc:
        print(f"[telegram] send failed: {exc}")
        return False
    return ok


def notify(text: str) -> bool:
    """Push a message to the owner (reminders, scheduled results). A no-op
    returning False when Telegram isn't configured."""
    token, owner = _settings()
    if not token or not owner:
        return False
    return send(owner, text)


# -- seeing the screen from Telegram (2026-10-09) ----------------------------
# /screen sends one screenshot; /live [minutes] keeps ONE photo message
# updating every few seconds (editMessageMedia), so the chat doesn't fill up.
# Private windows (bank, password manager, incognito) are never captured.

_LIVE_INTERVAL = 5.0
_LIVE_MAX_MINUTES = 15
_live_stop = threading.Event()
_live_thread: threading.Thread | None = None
_live_gen = 0  # bumped by every start_*; a loop whose number is stale must exit
_session_lock = threading.RLock()

# /livevideo (2026-11-22): near-live video instead of a photo every 5 s. The
# Bot API can't host a real live stream, so we record short MP4 clips and send
# each one (sendVideo, streamable) as soon as it's done. No model ever sees a
# frame, so this costs zero tokens.
# 2026-11-23: clips are now recorded by the bundled ffmpeg (gdigrab, 10 fps,
# H.264, at most 720p) as one continuous video, not stitched from screenshots
# at 2 fps -- that still looked like "a screenshot every few seconds".
# Clips where nothing on screen changed are not sent at all.
_VIDEO_SEGMENT_SECONDS = 30.0
_VIDEO_FPS = 10
_VIDEO_MAX_SIZE = (1280, 720)
_VIDEO_MAX_BYTES = 45_000_000  # bots may upload up to 50 MB
_VIDEO_ENCODERS = ("libx264", "h264_mf", "mpeg4")  # H.264 if this ffmpeg has it, else MPEG-4
_VIDEO_POLL = 0.5          # how often the privacy check runs while recording
_VIDEO_MAX_FAILURES = 3    # recording errors in a row before live video gives up
_video_encoder: str | None = None  # the encoder that worked last time
_FFMPEG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ffmpeg.exe")  # bundled


def _private_window() -> str:
    try:
        import computer_use
        from desktop.runtime import get_desktop_manager
        window = get_desktop_manager().windows.get_active_window()
        title = str(getattr(window, "title", "") or "")
        return title if title and computer_use._PRIVACY_RE.search(title) else ""
    except Exception:
        return ""


# Live video records for minutes, so it is stricter than a one-off screenshot:
# ANY visible (not minimised) window with a sensitive title blanks the frame,
# not just the focused one, and a failed check counts as private (fail closed).
_VIDEO_EXTRA_PRIVATE_RE = re.compile(
    r"sign[- ]?in|log[- ]?in|wallet|paypal|authenticator|verification code|one[- ]time|"
    r"\b2fa\b|\botp\b|\bssn\b|lastpass",
    re.IGNORECASE,
)


def _visible_private_title() -> str:
    """Title of any visible top-level window that looks private, '' if none.
    Raises if the window list can't be read -- the caller fails closed."""
    import win32gui
    import computer_use

    found: list[str] = []

    def visit(hwnd, _):
        if found or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
            return True
        title = win32gui.GetWindowText(hwnd) or ""
        if title and (computer_use._PRIVACY_RE.search(title) or _VIDEO_EXTRA_PRIVATE_RE.search(title)):
            found.append(title)
        return True

    win32gui.EnumWindows(visit, None)
    return found[0] if found else ""


def _private_on_screen() -> str:
    """For live video: a reason to blank this frame, or '' if it's safe."""
    try:
        return _private_window() or _visible_private_title()
    except Exception:
        return "privacy check unavailable"


def capture_screen_jpeg(max_size=(1600, 1000), quality: int = 70) -> tuple[bytes | None, str]:
    """(jpeg bytes, '') or (None, reason). Never raises."""
    private = _private_window()
    if private:
        return None, f"A private window is in front ('{private[:40]}'), so I won't capture it."
    try:
        import io
        from PIL import ImageGrab
        img = ImageGrab.grab()
        img.thumbnail(max_size)
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=quality)
        return buf.getvalue(), ""
    except Exception as exc:
        return None, f"I couldn't capture the screen ({type(exc).__name__})."


def _api_multipart(method: str, data: dict, files: dict, timeout: float = 30.0) -> dict:
    token, _ = _settings()
    http = _http
    if http is None:
        import requests
        http = requests
    response = http.post(API.format(token=token, method=method), data=data, files=files, timeout=timeout)
    try:
        return response.json()
    except Exception:
        return {"ok": False}


def send_photo(chat_id, jpeg: bytes, caption: str = "") -> dict:
    try:
        return _api_multipart("sendPhoto", {"chat_id": chat_id, "caption": caption[:1000]},
                              {"photo": ("screen.jpg", jpeg, "image/jpeg")})
    except Exception as exc:
        print(f"[telegram] sendPhoto failed: {exc}")
        return {"ok": False}


def send_screenshot(chat_id) -> bool:
    import datetime as _dt
    jpeg, reason = capture_screen_jpeg()
    if jpeg is None:
        send(chat_id, reason)
        return False
    result = send_photo(chat_id, jpeg, f"Your screen at {_dt.datetime.now():%I:%M:%S %p}")
    return bool(result.get("ok"))


def send_screenshot_to_owner() -> str:
    """Sends a screenshot of the user's PC screen to their Telegram, so they
    can see it on their phone. Call when the user asks to see their screen
    remotely ("show me my screen", "what's on my PC right now"). Private
    windows (bank, password manager, incognito) are never captured."""
    _, owner = _settings()
    if not owner:
        return "Telegram isn't set up, so I can't send you the screen."
    return "Sent your screen to Telegram." if send_screenshot(owner) else "I couldn't send the screenshot."


def _live_loop(chat_id, minutes: float, gen: int | None = None) -> None:
    import datetime as _dt
    import json as _json
    deadline = time.time() + minutes * 60
    message_id = None
    last = None
    while (not _live_stop.is_set() and time.time() < deadline
           and (gen is None or gen == _live_gen)):
        jpeg, reason = capture_screen_jpeg(quality=60)
        stamp = f"{_dt.datetime.now():%I:%M:%S %p}"
        caption = f"LIVE {stamp} -- /stoplive to end"
        try:
            if jpeg is None:
                if message_id is not None:
                    _post("editMessageCaption", {"chat_id": chat_id, "message_id": message_id,
                                                 "caption": f"Paused {stamp}: {reason}"})
                else:
                    send(chat_id, reason)
            elif message_id is None:
                result = send_photo(chat_id, jpeg, caption)
                message_id = (result.get("result") or {}).get("message_id")
                if message_id is None:
                    send(chat_id, "Couldn't start the live view.")
                    return
            elif jpeg != last:
                media = _json.dumps({"type": "photo", "media": "attach://frame", "caption": caption})
                result = _api_multipart("editMessageMedia",
                                        {"chat_id": chat_id, "message_id": message_id, "media": media},
                                        {"frame": ("screen.jpg", jpeg, "image/jpeg")})
                if not result.get("ok") and "not modified" not in str(result.get("description", "")):
                    message_id = None  # message gone (deleted?): start a fresh one next tick
            last = jpeg
        except Exception as exc:
            print(f"[telegram] live view error: {exc}")
        _live_stop.wait(_LIVE_INTERVAL)
    if message_id is not None:
        try:
            _post("editMessageCaption", {"chat_id": chat_id, "message_id": message_id,
                                         "caption": "Live view ended. /livephoto to start again."})
        except Exception:
            pass


def _clamp_minutes(minutes) -> float:
    try:
        value = float(minutes or 3.0)
    except (TypeError, ValueError):
        value = 3.0
    if value != value:  # NaN
        value = 3.0
    return max(0.5, min(value, _LIVE_MAX_MINUTES))


def _start_session(target, chat_id, minutes: float, name: str) -> None:
    """Stop whatever live session is running and start a new one. The
    generation number lets a slow old thread (mid-upload) notice it has been
    replaced even after _live_stop is cleared for the new one."""
    global _live_thread, _live_gen
    # Telegram's poll thread and an agent tool thread can both get here; the
    # lock keeps it to exactly one current session.
    with _session_lock:
        _live_gen += 1  # before stop_live(): the old loop must see it is superseded and stay quiet
        gen = _live_gen
        stop_live()
        _live_stop.clear()
        _live_thread = threading.Thread(target=target, args=(chat_id, minutes, gen), name=name, daemon=True)
        _live_thread.start()


def start_live(chat_id, minutes: float = 3.0) -> str:
    minutes = _clamp_minutes(minutes)
    _start_session(_live_loop, chat_id, minutes, "telegram-live")
    return f"Live view for {minutes:g} min, updating every {int(_LIVE_INTERVAL)} s in one message. /stoplive to end."


# -- live video: short MP4 clips --------------------------------------------

def _ffmpeg_exe() -> str:
    """The bundled ffmpeg.exe if it's there, else the absolute path of the
    'ffmpeg' on PATH, else ''. A bare "ffmpeg" is never returned: Windows
    would look in the current folder first, where anything could sit."""
    if os.path.exists(_FFMPEG_PATH):
        return _FFMPEG_PATH
    import shutil
    found = shutil.which("ffmpeg") or ""
    if found and os.path.dirname(os.path.abspath(found)).lower() == os.getcwd().lower():
        return ""  # an ffmpeg dropped in the working folder, not an installed one
    return found


def _unlink_quietly(path: str) -> None:
    """Delete a temp clip; retry briefly (Windows keeps the file locked for a
    moment after ffmpeg dies) and log if it still won't go."""
    for attempt in range(5):
        try:
            os.unlink(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            time.sleep(0.1 * (attempt + 1))
    print(f"[telegram] live video: couldn't delete temp clip {os.path.basename(path)}")


def _sweep_stale_clips(older_than: float = 120.0) -> None:
    """Delete leftover jarvis_live_*.mp4 files (from a crash or a hard kill),
    so a discarded clip never lingers in %TEMP%."""
    import glob
    import tempfile
    cutoff = time.time() - older_than
    for path in glob.glob(os.path.join(tempfile.gettempdir(), "jarvis_live_*.mp4")):
        try:
            if os.path.getmtime(path) < cutoff:
                os.unlink(path)
        except OSError:
            pass


def _encoder_args(encoder: str) -> list[str]:
    if encoder == "libx264":
        return ["-preset", "veryfast", "-crf", "28", "-profile:v", "main"]
    if encoder == "h264_mf":
        return ["-b:v", "1500k"]
    return ["-q:v", "5"]  # mpeg4


def _ffmpeg_cmd(encoder: str, seconds: float, path: str) -> list[str]:
    """One continuous screen recording of `seconds` into `path`: the whole
    desktop at _VIDEO_FPS, scaled down to fit _VIDEO_MAX_SIZE with even
    width/height, yuv420p + faststart so Telegram plays it inline."""
    width, height = _VIDEO_MAX_SIZE
    scale = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
             "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p")
    return [
        _ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-f", "gdigrab", "-framerate", str(_VIDEO_FPS), "-draw_mouse", "1", "-i", "desktop",
        "-t", f"{seconds:g}", "-vf", scale, "-r", str(_VIDEO_FPS),
        "-c:v", encoder, *_encoder_args(encoder),
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an", path,
    ]


def _halt(proc) -> None:
    """Stop ffmpeg now. The clip is thrown away, so no graceful finish."""
    try:
        proc.terminate()
        proc.wait(timeout=0.8)  # stop_live only waits 2 s for the thread
    except Exception:
        try:
            proc.kill()
            proc.wait(timeout=0.5)
        except Exception:
            pass


def _screen_signature():
    """A tiny grey thumbnail of the screen -- enough to tell 'nothing moved'.
    Only compared, never stored or sent. None if the screen can't be read."""
    try:
        from PIL import ImageGrab
        return ImageGrab.grab().convert("L").resize((48, 27)).tobytes()
    except Exception:
        return None


def _record_one(encoder: str, seconds: float, stop_check, on_tick) -> tuple[bytes | None, str]:
    """Record one clip with one encoder. Returns (mp4, '') or (None, reason):
    'stopped', 'private', 'failed' (this encoder / capture didn't work) or
    'no_ffmpeg'. The temp file is always deleted."""
    import subprocess
    import tempfile

    exe = _ffmpeg_exe()
    if not exe:
        return None, "no_ffmpeg"
    fd, path = tempfile.mkstemp(prefix="jarvis_live_", suffix=".mp4")
    os.close(fd)
    proc = None
    try:
        try:
            proc = subprocess.Popen(
                _ffmpeg_cmd(encoder, seconds, path),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except FileNotFoundError:
            return None, "no_ffmpeg"
        watchdog = time.monotonic() + seconds + 20  # a hung ffmpeg must not hang the session
        while True:
            try:
                proc.wait(timeout=_VIDEO_POLL)
                break
            except subprocess.TimeoutExpired:
                pass
            if stop_check():
                _halt(proc)
                return None, "stopped"
            # Fail closed: a private window, or a check that can't run, throws
            # the WHOLE clip away -- nothing recorded so far is ever sent.
            if _private_on_screen():
                _halt(proc)
                return None, "private"
            if on_tick is not None:
                on_tick()
            if time.monotonic() > watchdog:
                _halt(proc)
                return None, "failed"
        # One last check covers the final half-second before ffmpeg finished.
        if _private_on_screen():
            return None, "private"
        if stop_check():
            return None, "stopped"
        if proc.returncode != 0:
            return None, "failed"
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError:
            return None, "failed"
        return (data, "") if data else (None, "failed")
    finally:
        if proc is not None and proc.poll() is None:
            _halt(proc)
        _unlink_quietly(path)


def _record_clip(seconds: float, stop_check, on_tick=None) -> tuple[bytes | None, str]:
    """Record a continuous MP4 of the screen with ffmpeg. (mp4, '') or
    (None, reason) where reason is 'private', 'stopped', 'no_ffmpeg',
    'encode_failed' (no encoder in this ffmpeg works) or 'failed' (the encoder
    that worked before failed this time -- usually a locked screen or UAC).

    Privacy: the screen is checked before ffmpeg starts and every
    _VIDEO_POLL seconds while it records; if a private window shows up, ffmpeg
    is killed and the clip deleted unsent. Up to ~0.5 s of that window can be
    in the temp file before it is deleted; it never leaves the PC."""
    global _video_encoder
    if _private_on_screen():
        return None, "private"
    cached = _video_encoder
    for encoder in ((cached,) if cached else _VIDEO_ENCODERS):
        mp4, reason = _record_one(encoder, seconds, stop_check, on_tick)
        if mp4 is not None:
            if _video_encoder != encoder:
                print(f"[telegram] live video: recording with ffmpeg ({encoder}).")
            _video_encoder = encoder
            return mp4, ""
        if reason != "failed":
            return None, reason
    return None, ("failed" if cached else "encode_failed")


def send_video(chat_id, mp4: bytes, caption: str = "", width: int = 0, height: int = 0,
               duration: int = 0) -> dict:
    data = {"chat_id": chat_id, "caption": caption[:1000], "supports_streaming": "true"}
    if width and height:
        data.update(width=str(width), height=str(height))
    if duration:
        data["duration"] = str(int(duration))
    try:
        return _api_multipart("sendVideo", data, {"video": ("screen.mp4", mp4, "video/mp4")}, timeout=120)
    except Exception as exc:
        print(f"[telegram] sendVideo failed ({type(exc).__name__})")  # str(exc) can hold the bot-token URL
        return {"ok": False}


def _live_video_loop(chat_id, minutes: float, gen: int) -> None:
    import datetime as _dt
    import math

    def alive() -> bool:
        return gen == _live_gen and not _live_stop.is_set()

    _sweep_stale_clips()
    segments = max(1, math.ceil(minutes * 60 / _VIDEO_SEGMENT_SECONDS))
    deadline = time.monotonic() + minutes * 60
    last_sig = None      # screen signature at the end of the last clip
    told_static = told_paused = False
    failures = sent = n = 0
    while alive() and n < segments:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        started = _dt.datetime.now()
        t0 = time.monotonic()
        seen = {"changed": False}

        def watch() -> None:
            nonlocal last_sig
            sig = _screen_signature()
            if sig is not None:
                if last_sig is None or sig != last_sig:
                    seen["changed"] = True
                last_sig = sig

        try:
            watch()
            mp4, reason = _record_clip(min(_VIDEO_SEGMENT_SECONDS, remaining), lambda: not alive(), watch)
        except Exception as exc:
            print(f"[telegram] live video error ({type(exc).__name__})")
            send(chat_id, f"Live video hit an error ({type(exc).__name__}) and stopped.")
            return
        if not alive():
            break
        if reason == "private":
            if not told_paused:
                send(chat_id, "Live video paused: a private window (bank, password, sign-in...) is open "
                              "on screen, or I can't check or see the screen. I'll resume when that clears.")
                told_paused = True
            _live_stop.wait(_VIDEO_POLL * 4)
            continue
        if reason == "no_ffmpeg":
            send(chat_id, "I couldn't record the screen on this PC (ffmpeg isn't installed), so live video "
                          "stopped. /livephoto still works (photo updates).")
            return
        if mp4 is None:
            # 'failed' or 'encode_failed': a locked screen or UAC prompt makes
            # every encoder fail too, so retry a few times before giving up.
            failures += 1
            if failures >= _VIDEO_MAX_FAILURES:
                why = ("ffmpeg couldn't encode video here" if reason == "encode_failed"
                       else "recording kept failing")
                send(chat_id, f"I couldn't record the screen on this PC ({why}), so live video stopped. "
                              "/livephoto still works (photo updates).")
                return
            _live_stop.wait(_VIDEO_POLL * 4)
            continue
        failures = 0
        told_paused = False
        n += 1
        if not seen["changed"]:
            if not told_static:
                send(chat_id, "Nothing on screen is changing, so I'm not sending clips until something moves.")
                told_static = True
            continue
        told_static = False
        if len(mp4) > _VIDEO_MAX_BYTES:
            send(chat_id, f"Clip {n} was too big to send ({len(mp4) // 1_000_000} MB), skipped.")
            continue
        if not alive():
            break
        caption = f"LIVE {n}/{segments} -- from {started:%I:%M:%S %p} -- /stoplive to end"
        result = send_video(chat_id, mp4, caption, duration=max(1, round(time.monotonic() - t0)))
        if result.get("ok"):
            sent += 1
            if sent == 1:
                print(f"[telegram] live video: first clip sent ({len(mp4) // 1024} KB).")
        else:
            print(f"[telegram] live video: clip {n} not sent ({result.get('description', 'no reason')}).")
    if gen != _live_gen:
        return  # replaced by a newer session; it does the talking now
    word = "stopped" if _live_stop.is_set() else "ended"
    send(chat_id, f"Live video {word} ({sent} clip{'s' if sent != 1 else ''} sent). /live to start again.")


def start_live_video(chat_id, minutes: float = 3.0) -> str:
    minutes = _clamp_minutes(minutes)
    import math
    clips = max(1, math.ceil(minutes * 60 / _VIDEO_SEGMENT_SECONDS))
    _start_session(_live_video_loop, chat_id, minutes, "telegram-livevideo")
    return (f"Live video for {minutes:g} min: {clips} clip{'s' if clips != 1 else ''} of "
            f"{int(_VIDEO_SEGMENT_SECONDS)} s, each sent as soon as it's recorded. /stoplive to end.")


def stream_screen_to_owner(minutes: float = 3.0) -> str:
    """Streams near-live video of the user's PC screen to their Telegram as
    continuous 30-second MP4 clips (recorded with ffmpeg) for a few minutes
    (default 3). Call when the user wants to watch their screen live from
    their phone. A clip is thrown away unsent if any visible window title
    looks private (bank, password manager, sign-in, incognito) while it
    records; this is a title check, not a guarantee."""
    _, owner = _settings()
    if not owner:
        return "Telegram isn't set up, so I can't stream your screen."
    return start_live_video(owner, minutes)


def stop_live() -> None:
    with _session_lock:
        _live_stop.set()
        if _live_thread is not None and _live_thread.is_alive() and _live_thread is not threading.current_thread():
            _live_thread.join(timeout=2)


# -- remote confirmation ----------------------------------------------------

_YES = re.compile(r"\b(yes|yeah|yep|yup|y|confirm|go ahead|do it|ok|okay)\b")
_NO = re.compile(r"\b(no|nope|don'?t|cancel|stop|n)\b")


def ask_owner_to_confirm(description: str, timeout: float = 90.0) -> bool:
    """Ask the owner in the chat; True only on an explicit yes. Silence,
    'no', or anything ambiguous is a NO -- same rule as voice.confirm."""
    global _pending_confirm
    _, owner = _settings()
    if not owner:
        return False
    with _confirm_lock:
        _pending_confirm = queue.Queue(maxsize=1)
        box = _pending_confirm
    try:
        send(owner, f"JARVIS wants to: {description}\nReply yes to allow, no to cancel (times out in {int(timeout)}s).")
        try:
            answer = box.get(timeout=timeout).strip().lower()
        except queue.Empty:
            send(owner, "No answer, so I cancelled that.")
            return False
        if _NO.search(answer):
            return False
        return bool(_YES.search(answer))
    finally:
        with _confirm_lock:
            _pending_confirm = None


def _deliver_confirmation(text: str) -> bool:
    with _confirm_lock:
        box = _pending_confirm
    if box is None:
        return False
    try:
        box.put_nowait(text)
    except queue.Full:
        pass
    return True


# -- message handling -------------------------------------------------------

HELP = (
    "I'm JARVIS. Message me like you'd talk to me at the PC.\n"
    "/status - which brains are ready\n"
    "/log - the last lines of my log\n"
    "/restart - restart me (e.g. after an update)\n"
    "/screen - a screenshot of your PC\n"
    "/live [minutes] - live video of your screen (30 s clips, default 3 min); /stoplive to end\n"
    "/livephoto [minutes] - lighter: one photo that updates every few seconds\n"
    "/selfcheck - how I've been doing lately\n"
    "stop - emergency stop\n"
    "Anything that changes your PC will ask you yes/no here first."
)


def _status_text() -> str:
    lines = []
    try:
        import gemini_client
        ready = gemini_client._ready(gemini_client.STRONG_MODELS)
        fast = gemini_client._ready(gemini_client.FAST_MODELS)
        lines.append(f"Gemini strong ready: {', '.join(ready) or 'none (cooling down)'}")
        lines.append(f"Gemini fast ready: {', '.join(fast) or 'none (cooling down)'}")
    except Exception as exc:
        lines.append(f"Gemini status unavailable ({type(exc).__name__})")
    try:
        import free_brain
        lines.append("Free backups:\n" + free_brain.status())
    except Exception:
        pass
    return "\n".join(lines)


def handle_update(update: dict, handler) -> None:
    """Route one Telegram update. Separated from the poll loop for tests."""
    message = update.get("message") or update.get("edited_message") or {}
    text = (message.get("text") or "").strip()
    chat_id = str((message.get("chat") or {}).get("id", ""))
    if not text or not chat_id:
        return
    _, owner = _settings()

    if not owner:
        code = _pair_code()
        if code and text == code:
            _save_owner(chat_id)
            send(chat_id, "Paired. I'll answer only you from now on. " + HELP)
            print(f"[telegram] Paired with owner chat {chat_id}.")
            return
        send(chat_id, f"Your chat id is {chat_id}. Put TELEGRAM_OWNER_ID={chat_id} in JARVIS's .env and restart it. Until then I won't act on messages.")
        return
    if chat_id != owner:
        print(f"[telegram] Ignored a message from unknown chat {chat_id}.")
        return

    if _deliver_confirmation(text):
        return

    lowered = text.lower()
    if lowered in ("/start", "/help", "help"):
        send(chat_id, HELP)
        return
    if lowered in ("/status", "status"):
        send(chat_id, _status_text())
        return
    if lowered in ("/screen", "screen", "/screenshot"):
        threading.Thread(target=send_screenshot, args=(chat_id,), daemon=True).start()
        return
    # 2026-11-23 (owner): "I thought it would be a live stream video, it's still
    # a screenshot every 5 secs". /live is now the video; the old updating
    # photo is /livephoto (also the automatic fallback when video can't run).
    head = (lowered.split() or [""])[0].split("@")[0]
    if head in ("/live", "/livevideo", "/video"):
        parts = lowered.split()
        send(chat_id, start_live_video(chat_id, parts[1] if len(parts) > 1 else 3.0))
        return
    if head in ("/livephoto", "/livephotos"):
        parts = lowered.split()
        try:
            minutes = float(parts[1]) if len(parts) > 1 else 3.0
        except ValueError:
            minutes = 3.0
        send(chat_id, start_live(chat_id, minutes))
        return
    if lowered in ("/stoplive", "stoplive", "stop live"):
        stop_live()
        return
    if lowered in ("/restart",):
        from pathlib import Path as _P
        _P(__file__).with_name(".restart_request").write_text("restart", encoding="utf-8")
        send(chat_id, "Restarting -- back in about 20 seconds.")
        return
    if lowered in ("/log", "log"):
        send(chat_id, _log_tail())
        return
    if lowered in ("/selfcheck", "selfcheck", "/self"):
        try:
            import metacog
            send(chat_id, metacog.self_assessment())
        except Exception as exc:
            send(chat_id, f"Self-check unavailable ({type(exc).__name__}).")
        return
    if lowered in ("stop", "/stop", "cancel", "emergency stop"):
        stop_live()
        try:
            from security.runtime import emergency_stop
            emergency_stop.trigger()
        except Exception:
            pass
        send(chat_id, "Stopped.")
        return

    if not _work_lock.acquire(blocking=False):
        send(chat_id, "Still working on your last message -- one moment.")
        return

    print(f"[telegram] You: {text[:300]}")

    def _work():
        try:
            try:
                _post("sendChatAction", {"chat_id": chat_id, "action": "typing"}, timeout=5)
            except Exception:
                pass
            try:
                import voice
                with voice.remote_confirmation(ask_owner_to_confirm):
                    reply = handler(text)
            except ImportError:
                reply = handler(text)
            except Exception as exc:
                reply = f"Sorry, something went wrong: {type(exc).__name__}: {exc}"
            print(f"[telegram] Jarvis: {str(reply)[:300]}")
            send(chat_id, reply)
        finally:
            _work_lock.release()

    threading.Thread(target=_work, name="telegram-command", daemon=True).start()


def _log_tail(lines: int = 25) -> str:
    """Last meaningful log lines (HTTP request noise filtered out)."""
    from pathlib import Path
    path = Path(__file__).with_name("jarvis.log")
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 60000))
            text = fh.read().decode("utf-8", errors="replace")
    except Exception as exc:
        return f"Couldn't read the log ({type(exc).__name__})."
    keep = [
        l[11:] if len(l) > 11 and l[4] == "-" else l  # drop the date, keep the time
        for l in text.splitlines()
        if l.strip() and "HTTP Request:" not in l and "AFC is enabled" not in l
    ]
    return "\n".join(keep[-lines:]) or "The log is empty."


# ── cloud relay mode (2026-10-08: "can I use the bot when my PC is off?") ──
# With TELEGRAM_RELAY_URL set, Telegram talks to a free Cloudflare Worker
# (relay/worker.js) instead of this PC. The PC polls the relay every few
# seconds; while it does, messages come here exactly as before. When the PC is
# off, the relay answers from the cloud with Gemini and queues anything that
# needs the PC, which arrives here when it's back ("while you were away").

_RELAY_POLL_SECONDS = 3.0
_RELAY_SYNC_SECONDS = 600.0


def _relay_url() -> str:
    import os
    return os.getenv("TELEGRAM_RELAY_URL", "").strip().rstrip("/")


def _relay_key() -> str:
    """The secret this PC uses with the relay; generated once and saved to .env."""
    import os
    import secrets
    from pathlib import Path

    key = os.getenv("TELEGRAM_RELAY_KEY", "").strip()
    if len(key) >= 32:
        return key
    key = secrets.token_hex(24)
    env = Path(__file__).with_name(".env")
    try:
        lines = env.read_text(encoding="utf-8").splitlines() if env.exists() else []
        lines = [l for l in lines if not l.startswith("TELEGRAM_RELAY_KEY=")]
        lines.append(f"TELEGRAM_RELAY_KEY={key}")
        env.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception as exc:
        print(f"[telegram] Couldn't save the relay key ({exc}).")
    os.environ["TELEGRAM_RELAY_KEY"] = key
    return key


def _relay_http():
    if _http is not None:
        return _http
    import requests
    return requests


def _profile_text() -> str:
    try:
        from prompts.loader import PromptComposer
        from pathlib import Path
        return PromptComposer(Path(__file__).with_name("prompts")).profile()[:6000]
    except Exception:
        return ""


def _recent_turns() -> list:
    try:
        import conversation_log
        return [[role, text[:1500]] for role, text in conversation_log.recent_turns()][-16:]
    except Exception:
        return []


def relay_register() -> bool:
    import config
    token, owner = _settings()
    if not owner:
        print("[telegram] Relay needs a paired owner first (TELEGRAM_OWNER_ID).")
        return False
    body = {
        "bot_token": token,
        "gemini_key": getattr(config, "GEMINI_API_KEY", ""),
        "groq_key": os.getenv("GROQ_API_KEY", "").strip(),
        "owner_id": owner,
        "pc_key": _relay_key(),
        "profile": _profile_text(),
        "timezone": "America/Chicago",
    }
    try:
        r = _relay_http().post(f"{_relay_url()}/register", json=body,
                               headers={"x-pc-key": _relay_key()}, timeout=20)
        data = r.json()
    except Exception as exc:
        print(f"[telegram] Relay registration failed ({exc}).")
        return False
    if not data.get("ok"):
        print(f"[telegram] Relay refused registration: {data.get('error') or data}")
        return False
    print(f"[telegram] Relay registered (bot @{data.get('bot')}); Telegram now reaches me through the cloud.")
    return True


_MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")
_VIRTUAL_HINTS = ("virtual", "hyper-v", "vpn", "tap-", "wan miniport", "bluetooth", "vmware",
                  "virtualbox", "loopback", "wi-fi", "wifi", "wireless", "802.11", "tailscale", "zerotier")


def _pick_wake_mac(rows) -> str:
    """rows: (connection_name, adapter_name, mac, transport) from `getmac /v`.
    Prefers a connected wired Ethernet adapter -- Wake-on-LAN needs one."""
    best = ""
    for name, adapter, mac, transport in rows:
        mac = (mac or "").strip()
        if not _MAC_RE.match(mac):
            continue
        label = f"{name} {adapter}".lower()
        if any(h in label for h in _VIRTUAL_HINTS):
            continue
        connected = "disconnected" not in (transport or "").lower() and "disabled" not in (transport or "").lower()
        if connected and "ethernet" in label:
            return mac.upper().replace("-", ":")
        if connected and not best:
            best = mac.upper().replace("-", ":")
    return best


def wake_mac() -> str:
    """This PC's wired MAC address, for Wake-on-LAN through the relay.
    WAKE_MAC in .env overrides the automatic pick."""
    override = os.getenv("WAKE_MAC", "").strip()
    if _MAC_RE.match(override):
        return override.upper().replace("-", ":")
    if os.name != "nt":
        return ""
    try:
        import csv
        import io
        import subprocess

        out = subprocess.run(["getmac", "/fo", "csv", "/nh", "/v"], capture_output=True, text=True,
                             timeout=10, creationflags=0x08000000).stdout
        return _pick_wake_mac([tuple(r) + ("",) * (4 - len(r)) for r in csv.reader(io.StringIO(out)) if r])
    except Exception:
        return ""


def _relay_sync() -> None:
    try:
        body = {"profile": _profile_text(), "recent": _recent_turns()}
        groq = os.getenv("GROQ_API_KEY", "").strip()
        if groq:
            body["groq_key"] = groq  # cloud fallback when Gemini is rate-limited
        mac = wake_mac()
        if mac:
            body["wake_mac"] = mac
        _relay_http().post(f"{_relay_url()}/pc/sync",
                           json=body,
                           headers={"x-pc-key": _relay_key()}, timeout=15)
    except Exception as exc:
        print(f"[telegram] Relay sync failed ({exc}).")


def relay_offline() -> None:
    """Tell the relay we're going away so it answers immediately."""
    if not _relay_url():
        return
    try:
        _relay_http().post(f"{_relay_url()}/pc/offline", json={},
                           headers={"x-pc-key": _relay_key()}, timeout=5)
    except Exception:
        pass


def _relay_handle(payload: dict, handler) -> None:
    turns = payload.get("cloud_turns") or []
    if turns:
        try:
            import conversation_log
            for t in turns:
                conversation_log.log_turn("model" if t.get("role") == "model" else "user",
                                          f"(via Telegram while the PC was off) {t.get('text', '')}")
        except Exception:
            pass
    _, owner = _settings()
    for m in payload.get("messages") or []:
        text = str(m.get("text", ""))
        chat_id = str(m.get("chat_id", owner))
        if m.get("queued"):
            if text.strip().lower().startswith(("/screen", "/live", "/video", "/log", "/status", "/selfcheck")):
                continue  # stale snapshot/status requests from while the PC was off
            send(chat_id, f"I'm back on your PC. Doing what you asked while I was off: \"{text}\"")
        handle_update({"update_id": -int(m.get("id", 0)), "message": {"chat": {"id": chat_id}, "text": text}}, handler)


def _relay_poll(handler) -> None:
    print(f"[telegram] Channel online via cloud relay {_relay_url()}.")
    registered = relay_register()
    last_sync = 0.0
    failures = 0
    backoff = _RELAY_POLL_SECONDS
    import time as _time
    while not _stop.is_set():
        try:
            if not registered:
                registered = relay_register()
                if not registered:
                    raise RuntimeError("not registered")
            if _time.time() - last_sync > _RELAY_SYNC_SECONDS:
                _relay_sync()
                last_sync = _time.time()
            r = _relay_http().get(f"{_relay_url()}/pc/poll", headers={"x-pc-key": _relay_key()}, timeout=15)
            if getattr(r, "status_code", 200) == 401:
                registered = False
                raise RuntimeError("relay rejected the PC key")
            _relay_handle(r.json(), handler)
            if failures >= 3:
                print(f"[telegram] Relay reachable again after {failures} failed polls.")
            failures = 0
            backoff = _RELAY_POLL_SECONDS
        except Exception as exc:
            # 2026-11-14: Wi-Fi blips logged ~120 tracebacks in 5 days. Log the
            # first failure, then only every 20th, plus one line on recovery.
            failures += 1
            if failures == 1 or failures % 20 == 0:
                print(f"[telegram] relay poll error #{failures} ({str(exc)[:160]}) -- retrying in {backoff:.0f}s.")
            backoff = min(backoff * 2, 60.0)
        _stop.wait(backoff)


def _poll(handler) -> None:
    offset = None
    backoff = 2.0
    print("[telegram] Channel online.")
    # A webhook left behind by relay mode blocks getUpdates; clear it.
    try:
        _post("deleteWebhook", {"drop_pending_updates": False})
    except Exception:
        pass
    while not _stop.is_set():
        try:
            payload = {"timeout": 50, "allowed_updates": ["message", "edited_message"]}
            if offset is not None:
                payload["offset"] = offset
            result = _post("getUpdates", payload, timeout=60)
            if not result.get("ok"):
                description = str(result.get("description", ""))
                if "unauthorized" in description.lower() or result.get("error_code") == 401:
                    print("[telegram] The bot token was rejected -- check TELEGRAM_BOT_TOKEN. Channel off.")
                    return
                raise RuntimeError(description or "getUpdates failed")
            backoff = 2.0
            for update in result.get("result", []):
                offset = int(update.get("update_id", 0)) + 1
                try:
                    handle_update(update, handler)
                except Exception as exc:
                    print(f"[telegram] update failed: {exc}")
        except Exception as exc:
            print(f"[telegram] poll error ({exc}) -- retrying in {backoff:.0f}s.")
            _stop.wait(backoff)
            backoff = min(backoff * 2, 60.0)


def start(handler) -> bool:
    """Start the background poller if a token is configured. ``handler`` maps
    the owner's message text to a reply string."""
    global _thread
    if not enabled():
        return False
    if _thread is not None and _thread.is_alive():
        return True
    _stop.clear()
    target = _relay_poll if _relay_url() else _poll
    _thread = threading.Thread(target=target, args=(handler,), name="telegram-poll", daemon=True)
    _thread.start()
    if _relay_url():
        import atexit
        atexit.register(relay_offline)
    return True


def stop() -> None:
    _stop.set()
    relay_offline()
