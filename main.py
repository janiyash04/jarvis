"""
Jarvis - a personal, always-on voice assistant for your PC.

Run with a visible console (useful while testing / reading errors):
    python main.py

Run with NO console window, in the background (like Siri):
    pythonw main.py

Jarvis starts minimized on the Windows taskbar while its voice runtime stays
active. Wake, listening, thinking, and speaking never restore the dashboard;
only an explicit dashboard command does. Say "go back to sleep" to end an
active session or "quit"/"exit" to shut Jarvis down completely.
"""

import time

_IMPORT_STARTED = time.perf_counter()
_STARTUP_STARTED = _IMPORT_STARTED

import re
import threading

import logging_config
logging_config.configure()  # first thing, before anything else can log or fail silently

import assignments
import conversation_log
import dashboard_bridge
from core import LifecycleState, StateManager, TaskState, VoiceState
from tray import JarvisTray
from ui import JarvisUI
from planner import (
    DashboardIntent,
    IntentKind,
    PlanExecutor,
    PlanStatus,
    decompose_compound,
    detect_dashboard_intent,
    route_intent,
)
from security.runtime import emergency_stop
from providers import AIRequest
from providers.runtime import provider_router


def _answer(text: str, *, source: str) -> str:
    """The single grounded path to a spoken reply.

    Voice and typed input previously had two separate call sites that each
    ended in ``provider_router.generate(AIRequest(text)).text`` and spoke the
    result unchecked -- so any grounding fix had to be made twice and the
    model's last sentence was never reconciled against what actually ran.
    Both now funnel through here, which routes into the agent runtime
    (tool gateway -> verification -> execution ledger -> truthfulness guard).

    The request is classified first so an actionable ask can only reach a
    provider that genuinely has tools; a text-only fallback must never get
    the chance to narrate an action it cannot perform.
    """
    try:
        import sleep_mode
        sleep_mode.touch()  # never run the nightly review mid-conversation
    except Exception:
        pass
    from agent.risk import classify

    classification = classify(text)
    return provider_router.generate(
        AIRequest(
            text,
            metadata={
                "source": source,
                "kind": classification.kind.value,
                "risk": classification.risk.value,
            },
            requires_tools=classification.requires_tools,
        )
    ).text
from performance.models import MetricName
from performance.runtime import performance_tracker
from voice_manager import LegacyVoiceBackend, VoiceManager

performance_tracker.record_duration(
    MetricName.IMPORTS, _IMPORT_STARTED, tags={"module": "main"}
)

_stop_event = threading.Event()
_session_stop_event = threading.Event()

QUIT_PHRASES = (
    "quit",
    "exit",
    "quit jarvis",
    "exit jarvis",
    "close jarvis",
    "shut yourself down",
)
# "stop" alone is deliberately excluded — too generic, easy to trigger by accident.
SESSION_STOP_PHRASES = ("go back to sleep", "go to sleep", "stop listening", "that's all", "goodbye jarvis")
EMERGENCY_STOP_PHRASES = (
    "stop",
    "cancel",
    "cancel everything",
    "emergency stop",
    "be quiet",
    # 2026-11-14 (live log): typed "quiet" mid-session got the reply "Quiet."
    "quiet",
    "shut up",
    "shush",
    "hush",
    "stop talking",
)


_UNLOCK_RE = re.compile(r"\bunlock\b")


def _normalize(text: str) -> str:
    """Lowercases and strips punctuation, so speech-recognition variations
    like a trailing period or "okay, go back to sleep" still match a phrase
    via substring containment instead of requiring an exact match."""
    return re.sub(r"[^\w\s]", "", text).strip().lower()


def _matches_any(normalized_text: str, phrases) -> bool:
    return any(phrase in normalized_text for phrase in phrases)


def _cancel_automation() -> None:
    from automation.runtime import get_automation_manager

    get_automation_manager().cancel_all()


def _finish_active_session(state: StateManager) -> None:
    session_id = state.snapshot().session_id
    if session_id:
        conversation_log.end_session(session_id)
    state.end_session()


def _apply_startup_ui_preference(ui: JarvisUI) -> str:
    """Restores only safe, explicit UI preferences; minimized remains default."""
    try:
        from memory import recall_dashboard_preference

        mode = recall_dashboard_preference()
    except Exception:
        mode = "minimized"
    if mode == "full_dashboard":
        ui.show()
    elif mode == "orb":
        ui.pin_to_corner()
    else:
        mode = "minimized"
        ui.minimize_dashboard()
    return mode


def _structured_message(result: object) -> str:
    if isinstance(result, dict):
        return str(result.get("message") or "Done.")
    return str(result)


def _execute_deterministic_intent(intent) -> str:
    """Execute a clear local intent without consulting Gemini."""
    from actions import enter_kiosk_mode, exit_kiosk_mode, open_dashboard_widget
    from gesture import start_gesture_control, stop_gesture_control
    from tools.priority import (
        close_camera,
        get_datetime,
        media_control,
        open_application,
        open_camera,
        open_url,
        dismiss_dashboard,
        show_dashboard,
    )

    if intent.kind is IntentKind.STOP:
        emergency_stop.trigger()
        return "Stopped. I'm still listening."
    if intent.kind is IntentKind.DASHBOARD_SHOW:
        return _structured_message(show_dashboard())
    if intent.kind is IntentKind.DASHBOARD_MINIMIZE:
        return _structured_message(dismiss_dashboard())
    if intent.kind is IntentKind.KIOSK_ENTER:
        return enter_kiosk_mode()
    if intent.kind is IntentKind.KIOSK_EXIT:
        return exit_kiosk_mode()
    if intent.kind is IntentKind.CAMERA_OPEN:
        return _structured_message(open_camera())
    if intent.kind is IntentKind.CAMERA_CLOSE:
        return _structured_message(close_camera())
    if intent.kind is IntentKind.GESTURE_START:
        return start_gesture_control()
    if intent.kind is IntentKind.GESTURE_STOP:
        return stop_gesture_control()
    if intent.kind is IntentKind.MEDIA:
        return _structured_message(media_control(intent.arguments["action"]))
    if intent.kind is IntentKind.DATETIME:
        return _structured_message(get_datetime())
    if intent.kind is IntentKind.WIDGET_OPEN:
        return open_dashboard_widget(intent.arguments["widget"])
    if intent.kind is IntentKind.APP_OPEN:
        return _structured_message(open_application(intent.arguments["app_name"]))
    if intent.kind is IntentKind.URL_OPEN:
        return _structured_message(open_url(intent.arguments["url"]))
    raise ValueError(f"Unsupported deterministic intent: {intent.kind.value}")


def _plan_command(command: str):
    """Measure routing/decomposition only; action execution is excluded."""
    with performance_tracker.timer(MetricName.PLANNER):
        execution_plan = decompose_compound(command)
        if execution_plan is not None:
            return None, None, execution_plan
        dashboard_intent = detect_dashboard_intent(command)
        if dashboard_intent is not None:
            return dashboard_intent, None, None
        routed_intent = route_intent(command)
        return None, routed_intent, None


def jarvis_loop(
    ui: JarvisUI,
    tray: JarvisTray,
    state: StateManager,
    voice_manager: VoiceManager,
):
    # Voice-first startup: keep a normal taskbar entry but do not take focus.
    # Kiosk and pinned-orb modes remain available only through explicit tools.
    state.set_lifecycle(LifecycleState.RUNNING, reason="voice_runtime_started")
    _apply_startup_ui_preference(ui)
    state.set_voice_state(VoiceState.SPEAKING, reason="startup_greeting")
    voice_manager.speak("Jarvis is online. Say 'Hey Jarvis' to wake me up.")
    state.set_voice_state(VoiceState.SLEEPING, reason="startup_greeting_finished")

    while not _stop_event.is_set():
        state.set_lifecycle(LifecycleState.SLEEPING, reason="waiting_for_wake_word")
        state.set_voice_state(VoiceState.SLEEPING, reason="waiting_for_wake_word")
        tray.set_status("idle - say 'Hey Jarvis'")
        voice_manager.wait_for_wake_word()
        if _stop_event.is_set():
            break

        state.set_lifecycle(LifecycleState.RUNNING, reason="wake_word_detected")
        state.set_voice_state(VoiceState.WAKING, reason="wake_word_detected")
        session_id = state.start_session()
        conversation_log.start_session(session_id)
        # 2026-10-30: realtime voice (Gemini Live) first; the classic
        # listen -> think -> speak session if Live isn't available.
        outcome = _run_live_session(ui, tray, state, voice_manager)
        if outcome == "quit":
            _stop_event.set()
            _finish_active_session(state)
            voice_manager.close()
            ui.quit()
            break
        if outcome == "unavailable":
            _run_session(ui, tray, state, voice_manager)

    state.set_lifecycle(LifecycleState.SHUTTING_DOWN, reason="voice_runtime_stopped")
    tray.stop()


def _supervised_voice_loop(ui, tray, state, voice_manager):
    """2026-11-01: the voice loop runs on a daemon thread; an unexpected
    exception used to end it silently -- the window stayed up but Jarvis
    went deaf ("it just froze"). Log the traceback and restart the loop;
    after 5 crashes in 5 minutes, exit so the watchdog restarts the whole app."""
    import time as _time
    import traceback as _tb
    crashes: list[float] = []
    while not _stop_event.is_set():
        try:
            jarvis_loop(ui, tray, state, voice_manager)
            return  # normal shutdown
        except Exception:
            print("[main] Voice loop crashed -- restarting it:\n" + _tb.format_exc())
            now = _time.time()
            crashes = [t for t in crashes if now - t < 300] + [now]
            try:
                _finish_active_session(state)
            except Exception:
                pass
            if len(crashes) >= 5:
                print("[main] Voice loop keeps crashing -- restarting Jarvis.")
                import os as _os
                _os._exit(1)
            _time.sleep(2)


import json as _json
from pathlib import Path as _Path

_DAILY_STAMP = _Path(__file__).with_name("jarvis_daily.json")


def _due_briefing_text() -> str:
    """Today's first-wake briefing text (stamped as given), or ''."""
    try:
        import game_mode
        if game_mode.active():
            return ""  # 2026-11-14: not mid-game -- the briefing waits for the next wake
    except Exception:
        pass
    import datetime as _dtm
    if not 5 <= _dtm.datetime.now().hour < 14:
        return ""  # 2026-12-03: a "Good morning" briefing at 00:16 -- mornings only
    try:
        import config as _config
        if not getattr(_config, "AUTO_BRIEFING", True):
            return ""
        import datetime as _dt
        today = _dt.date.today().isoformat()
        try:
            last = _json.loads(_DAILY_STAMP.read_text(encoding="utf-8")).get("last_briefing", "")
        except Exception:
            last = ""
        if last == today:
            return ""
        import briefing
        text = briefing.get_daily_briefing() or ""
        if text:
            _DAILY_STAMP.write_text(_json.dumps({"last_briefing": today}), encoding="utf-8")
        return text
    except Exception as exc:
        print(f"[main] Auto-briefing skipped: {exc}")
        return ""


def _maybe_auto_briefing(ui: JarvisUI, voice_manager: VoiceManager):
    """2026-07-15 proactivity: on the FIRST wake of each day, greet with the
    daily briefing unprompted (Tony never had to ask for his morning
    rundown). Returns None when no briefing was given, otherwise the
    barge-in flag from speaking it. Never raises; any failure just means
    the ordinary "Yes?" happens instead."""
    try:
        import config as _config

        if not getattr(_config, "AUTO_BRIEFING", True):
            return None
        import datetime as _dt

        today = _dt.date.today().isoformat()
        try:
            last = _json.loads(_DAILY_STAMP.read_text(encoding="utf-8")).get("last_briefing", "")
        except Exception:
            last = ""
        if last == today:
            return None
        import briefing

        text = briefing.get_daily_briefing()
        if not text:
            return None
        # Stamp BEFORE speaking so a barge-in doesn't cause a repeat next wake.
        try:
            _DAILY_STAMP.write_text(_json.dumps({"last_briefing": today}), encoding="utf-8")
        except Exception:
            pass
        ui.push_reply(text)
        return voice_manager.speak(text)
    except Exception as exc:
        print(f"[main] Auto-briefing skipped: {exc}")
        return None


_ALREADY_GREETED = False


# 2026-12-03 (live log): woken by the TV or family talk, the realtime voice
# answered whatever it heard -- Hindi, Gujarati, Spanish, Italian, Portuguese.
# Speech in another language (or another script) that never mentions Jarvis is
# somebody else's conversation: end the session quietly instead of joining in.
_ENGLISH_HINTS = set("""
the a an to is are was were be been am i i'm im you your my me we our it it's its this that what what's whats
when where who why how can could would will should do does did don't dont not no yes yeah ok okay please
thanks thank hey hi hello jarvis open close play stop pause next previous skip turn set show tell check send
call text search find look go get give make take put start run and or but of in on for with from at by about up
down off now today tomorrow tonight time weather news song music volume screen app email calendar reminder
timer minute minutes hour hours just all some any more one two there here then also need want like know
""".split())


def _not_for_me(text: str) -> bool:
    words = re.findall(r"[^\W\d_]+(?:'[^\W\d_]+)?", (text or "").lower())
    if len(words) < 3 or "jarvis" in (text or "").lower():
        return False
    if any(ord(ch) > 0x24F for w in words for ch in w):  # Devanagari, Gujarati, CJK, Cyrillic...
        return True
    # Short words other languages share ("a", "me", "no", "de"...) don't count as English.
    return not any(w in _ENGLISH_HINTS and w not in {"a", "me"}
                   for w in words)


def _run_live_session(ui, tray, state, voice_manager) -> str:
    """One realtime (Gemini Live) session. Returns 'unavailable' when Live
    can't be used, so the caller falls back to the classic session."""
    try:
        import live_voice
    except Exception as exc:
        print(f"[live] Realtime voice not loaded ({exc}).")
        return "unavailable"
    if not live_voice.enabled():
        return "unavailable"

    def on_state(kind, text):
        ui.set_state(kind, text or {"listening": "Listening...", "speaking": "Speaking...",
                                     "thinking": "Thinking..."}.get(kind, ""))
        tray.set_status(f"{kind} (realtime)")
        voice_state = {"listening": VoiceState.LISTENING, "speaking": VoiceState.SPEAKING}.get(kind)
        if voice_state is not None:
            state.set_voice_state(voice_state, reason=f"live_{kind}")

    def on_turn(user, reply):
        try:
            import sleep_mode
            sleep_mode.touch()
        except Exception:
            pass
        ui.set_conversation(user, reply)
        if user:
            conversation_log.log_turn("user", user)
        if reply:
            conversation_log.log_turn("model", reply)

    def is_stop(text):
        normalized = _normalize(text)
        if normalized in QUIT_PHRASES:
            return "quit"
        if normalized in EMERGENCY_STOP_PHRASES:
            emergency_stop.trigger()
            return "stop"
        if _matches_any(normalized, SESSION_STOP_PHRASES):
            return "sleep"
        if _not_for_me(text):
            return "not_for_me"
        return None

    global _ALREADY_GREETED
    _session_stop_event.clear()
    ui.wake_shell()
    tray.set_status("active session (realtime)")
    # One voice: the greeting/briefing is spoken BY Live, not by the old
    # Piper voice (10-30: "I hear 2 voices"). A short chime marks the wake.
    briefing_text = _due_briefing_text()
    if briefing_text:
        ui.push_reply(briefing_text)
        opening = ("The user just woke you. Greet them in one short line, then give this briefing "
                   "naturally and briefly, in your own words:\n" + briefing_text)
    else:
        opening = None
    outcome = live_voice.run_session({
        "on_state": on_state, "on_turn": on_turn, "is_stop": is_stop,
        "should_end": lambda: _stop_event.is_set() or _session_stop_event.is_set(),
    }, opening_text=opening)
    if outcome == "unavailable":
        _ALREADY_GREETED = False
        return outcome
    print(f"[live] session ended: {outcome}")
    _session_stop_event.clear()
    if outcome in ("sleep", "idle", "session_time_limit", "error"):

        ui.set_state("idle", "")
        ui.to_background()
        state.set_voice_state(VoiceState.SLEEPING, reason=f"live_session_{outcome}")
    if outcome != "quit":
        _finish_active_session(state)
    return outcome


def _run_session(
    ui: JarvisUI,
    tray: JarvisTray,
    state: StateManager,
    voice_manager: VoiceManager,
):
    """An active session: stays open taking multiple commands with no need
    to repeat the wake word, until you say "go back to sleep" or "quit"."""
    _session_stop_event.clear()
    ui.wake_shell()  # ambient clock -> core ring (2026-07-15 smart modes)
    ui.set_assignments(assignments.get_assignments_summary())
    ui.set_state("listening", "Listening...")
    tray.set_status("active session")
    state.set_voice_state(VoiceState.SPEAKING, reason="session_acknowledgement")
    global _ALREADY_GREETED
    briefing_barge_in = _maybe_auto_briefing(ui, voice_manager)
    if briefing_barge_in is None and not _ALREADY_GREETED:
        voice_manager.speak("Yes?")
    _ALREADY_GREETED = False
    state.set_voice_state(VoiceState.LISTENING, reason="session_acknowledgement_finished")

    # A barge-in during the greeting/briefing rolls straight into listening.
    interrupted = bool(briefing_barge_in)

    while not _stop_event.is_set() and not _session_stop_event.is_set():
        try:
            if interrupted:
                # The user was already mid-sentence when they cut Jarvis off
                # -- don't wait around for a fresh utterance to start, just
                # capture what's still being said. A short timeout here is
                # deliberate (barge-in-detection latency means the very
                # first fraction of a second is already missed; no point
                # waiting longer on top of that).
                command = voice_manager.listen(timeout=1, phrase_time_limit=15)
            else:
                command = voice_manager.listen(timeout=10, phrase_time_limit=15)
        except OSError:
            # no microphone — fall back to typed input for this turn
            try:
                command = input("> ").strip().lower()
            except EOFError:
                # 2026-07-15 bug fix (log-verified 07-12 15:17): under pythonw
                # there is no console, so input() raises EOFError -- this used
                # to kill the whole session thread and leave Jarvis deaf. End
                # the session gracefully instead; the shell's typed input and
                # the tray still work.
                print("[main] No microphone and no console input -- ending the voice session.")
                _finish_active_session(state)
                return
        if _session_stop_event.is_set():
            _session_stop_event.clear()
            return
        interrupted = False

        if not command:
            continue  # silence — keep the session open and keep listening

        print(f"You: {command}")
        state.begin_request()
        normalized = _normalize(command)

        if normalized in EMERGENCY_STOP_PHRASES:
            emergency_stop.trigger()
            state.complete_request()
            state.set_voice_state(VoiceState.LISTENING, reason="emergency_stop")
            ui.set_state("listening", "Stopped")
            ui.set_conversation(command, "Stopped. I'm still listening.")
            continue

        if normalized in QUIT_PHRASES:
            # 2026-07-15 bug fix: this path used to only set _stop_event and
            # let jarvis_loop call tray.stop() -- which never runs the tray's
            # on_quit, so ui.quit()/voice_manager.close() never executed. The
            # tray icon vanished but the window stayed up with embedded apps
            # still parented (killing the process then destroys them). Do the
            # same full shutdown the tray Quit does.
            ui.set_conversation(command, "Goodbye.")
            state.set_voice_state(VoiceState.SPEAKING, reason="quit_response")
            voice_manager.speak("Goodbye.")
            _stop_event.set()
            _finish_active_session(state)
            voice_manager.close()
            ui.quit()  # releases embedded apps, restores taskbar, destroys the window -> ui.run() returns -> clean exit
            return

        if _matches_any(normalized, SESSION_STOP_PHRASES):
            ui.set_conversation(command, "Going back to sleep.")
            state.set_voice_state(VoiceState.SPEAKING, reason="session_sleep_response")
            voice_manager.speak("Okay, going back to sleep.")
            ui.set_state("idle", "")
            ui.to_background()  # still visible under your windows -- back at next "Hey Jarvis"
            state.set_voice_state(VoiceState.SLEEPING, reason="voice_session_ended")
            _finish_active_session(state)
            return  # back to the outer loop, waiting for "Hey Jarvis" again

        dashboard_intent, routed_intent, execution_plan = _plan_command(command)
        if dashboard_intent is DashboardIntent.SHOW:
            ui.show_dashboard_view()
            ui.cancel_auto_hide()
            ui.set_state("idle", "Dashboard")
            state.set_voice_state(VoiceState.SPEAKING, reason="dashboard_show_response")
            voice_manager.speak("Here's the dashboard.")
            state.set_voice_state(VoiceState.LISTENING, reason="dashboard_show_completed")
            state.complete_request()
            continue

        if dashboard_intent is DashboardIntent.MINIMIZE:
            ui.minimize_dashboard()
            ui.set_state("idle", "")
            state.set_voice_state(VoiceState.SPEAKING, reason="dashboard_minimize_response")
            voice_manager.speak("Dashboard minimized. I'm still listening.")
            state.set_voice_state(VoiceState.LISTENING, reason="dashboard_minimize_completed")
            state.complete_request()
            continue

        if routed_intent is not None:
            try:
                reply = _execute_deterministic_intent(routed_intent)
            except Exception as exc:
                reply = f"That local action failed: {exc}"
            ui.set_conversation(command, reply)
            state.set_voice_state(VoiceState.SPEAKING, reason="local_intent_response")
            interrupted = voice_manager.speak(reply)
            state.complete_request()
            state.set_voice_state(VoiceState.LISTENING, reason="local_intent_completed")
            continue

        if execution_plan is not None:
            state.begin_plan(execution_plan.plan_id)

            def execute_task(task):
                state.begin_task(task.task_id)
                return _execute_deterministic_intent(task.intent)

            plan_result = PlanExecutor(execute_task).execute(execution_plan)
            final_task_state = {
                PlanStatus.SUCCESS: TaskState.COMPLETED,
                PlanStatus.PARTIAL: TaskState.PARTIAL,
                PlanStatus.FAILED: TaskState.FAILED,
                PlanStatus.CANCELLED: TaskState.CANCELLED,
            }[plan_result.status]
            state.complete_plan(final_task_state)
            reply = plan_result.message
            ui.set_conversation(command, reply)
            state.set_voice_state(VoiceState.SPEAKING, reason="compound_plan_response")
            interrupted = voice_manager.speak(reply)
            state.complete_request()
            state.set_voice_state(VoiceState.LISTENING, reason="compound_plan_completed")
            continue

        #ui.show()  # 2026-07-10: a new command may arrive after the idle timer already sank Jarvis to the background -- rise for the turn
        ui.set_state("thinking", "Thinking...")
        ui.set_conversation(command, "")
        tray.set_status("thinking")

        try:
            reply = _answer(command, source="voice")
        except Exception as e:
            reply = f"Sorry, something went wrong: {e}"
            tray.notify(reply)

        ui.set_state("speaking", "Speaking...")
        ui.set_conversation(command, reply)
        tray.set_status("speaking (active session)")
        interrupted = voice_manager.speak(reply)

        if interrupted:
            state.set_voice_state(VoiceState.INTERRUPTED, reason="barge_in_detected")
        ui.set_state("listening", "Listening...")
        tray.set_status("active session")
        state.complete_request()
        ui.auto_hide_after(5)  # fades out again unless you ask to see it


def _make_on_quit(ui: JarvisUI, state: StateManager, voice_manager: VoiceManager):
    def _on_quit():
        _stop_event.set()
        state.set_lifecycle(LifecycleState.SHUTTING_DOWN, reason="tray_quit")
        _finish_active_session(state)
        voice_manager.close()
        ui.quit()  # 2026-07-11: pywebview rewrite -- no more Tkinter .root to reach into
    return _on_quit


_typed_lock = threading.Lock()  # serializes typed commands against each other


def _make_typed_handler(
    ui: JarvisUI,
    tray: JarvisTray,
    state: StateManager,
    voice_manager: VoiceManager,
):
    """2026-07-10 Shell integration: the new frontend has a real typed
    "ask jarvis..." input (dashboard mode). Commands from it get the same
    brain (provider router -> tools -> spoken reply) as voice commands,
    but never auto-hide the window afterward -- if you're typing, you're
    looking at the screen, and yanking the dashboard away mid-conversation
    would be hostile. The page already echoes the typed line into the log
    itself, so this only pushes the reply (ui.push_reply, not
    set_conversation)."""

    def _resolve_typed_command(text: str) -> tuple[str, str | None]:
        normalized = _normalize(text)
        if normalized in EMERGENCY_STOP_PHRASES:
            emergency_stop.trigger()
            return "Stopped. I'm still listening.", None
        if normalized in QUIT_PHRASES:
            return "Goodbye.", "quit"
        if _matches_any(normalized, SESSION_STOP_PHRASES):
            return "Okay, going back to sleep.", "sleep"
        if _UNLOCK_RE.search(normalized):
            return "I can't unlock the PC -- Windows needs your PIN or password at the keyboard.", None

        dashboard_intent, routed_intent, execution_plan = _plan_command(text)
        if dashboard_intent is DashboardIntent.SHOW:
            ui.show_dashboard_view()
            ui.cancel_auto_hide()
            return "Here's the dashboard.", None
        if dashboard_intent is DashboardIntent.MINIMIZE:
            ui.minimize_dashboard()
            return "Dashboard minimized.", None
        if routed_intent is not None:
            return _execute_deterministic_intent(routed_intent), None
        if execution_plan is not None:
            state.begin_plan(execution_plan.plan_id)

            def execute_task(task):
                state.begin_task(task.task_id)
                return _execute_deterministic_intent(task.intent)

            plan_result = PlanExecutor(execute_task).execute(execution_plan)
            final_task_state = {
                PlanStatus.SUCCESS: TaskState.COMPLETED,
                PlanStatus.PARTIAL: TaskState.PARTIAL,
                PlanStatus.FAILED: TaskState.FAILED,
                PlanStatus.CANCELLED: TaskState.CANCELLED,
            }[plan_result.status]
            state.complete_plan(final_task_state)
            return plan_result.message, None
        return _answer(text, source="typed"), None

    def _on_typed(text: str):
        with _typed_lock:
            print(f"You (typed): {text}")
            state.begin_request()
            ui.cancel_auto_hide()
            ui.set_state("thinking", "Thinking...")
            tray.set_status("thinking")
            control = None
            try:
                reply, control = _resolve_typed_command(text)
            except Exception as e:
                reply = f"Sorry, something went wrong: {e}"
                tray.notify(reply)
            ui.set_state("speaking", "Speaking...")
            ui.push_reply(reply)
            tray.set_status("speaking")
            voice_manager.speak(reply)
            if control == "quit":
                _stop_event.set()
                state.set_lifecycle(LifecycleState.SHUTTING_DOWN, reason="typed_quit")
                _finish_active_session(state)
                state.complete_request()
                voice_manager.close()
                ui.quit()
                return
            if control == "sleep":
                _session_stop_event.set()
                ui.to_background()
                state.set_voice_state(VoiceState.SLEEPING, reason="typed_session_ended")
                _finish_active_session(state)
            ui.set_state("idle", "")
            next_voice_state = (
                VoiceState.LISTENING if state.snapshot().session_id else VoiceState.SLEEPING
            )
            state.set_voice_state(next_voice_state, reason="typed_request_completed")
            state.complete_request()
            tray.set_status("idle - say 'Hey Jarvis'")

    return _on_typed


def _speak_and_notify(voice_manager: VoiceManager):
    """Speaker for proactive announcements: say it, and (best-effort) push it
    to Telegram so it reaches you when you're away from the PC."""

    def _speak(text: str):
        result = voice_manager.speak(text)
        try:
            import telegram_channel
            telegram_channel.notify(text)
        except Exception:
            pass
        return result

    return _speak


_remote_lock = threading.Lock()


def _make_remote_handler(state: StateManager):
    """2026-10-08: the brain for remote channels (Telegram). Same routing as a
    typed command -- deterministic intents, compound plans, then the grounded
    agent path -- minus the window/quit/sleep controls that only make sense
    at the PC. Replies are returned as text, not spoken."""

    def _handle(text: str) -> str:
        with _remote_lock:
            normalized = _normalize(text)
            if normalized in EMERGENCY_STOP_PHRASES:
                emergency_stop.trigger()
                return "Stopped."
            if normalized in QUIT_PHRASES or _matches_any(normalized, SESSION_STOP_PHRASES):
                return "I can't be shut down or put to sleep remotely -- do that at the PC."
            if _UNLOCK_RE.search(normalized):
                # 2026-11-18: "can u unlock it?" ran power.lock and said "It's unlocked."
                return "I can't unlock the PC -- Windows needs your PIN or password at the keyboard."
            state.begin_request()
            try:
                dashboard_intent, routed_intent, execution_plan = _plan_command(text)
                # 2026-11-18 (live log): "close the dashboard" from Telegram got
                # "I left it as it is" four times. Do what was asked.
                if dashboard_intent is not None:
                    import dashboard_bridge
                    if dashboard_intent is DashboardIntent.MINIMIZE:
                        dashboard_bridge.minimize_dashboard()
                        ok = dashboard_bridge.is_minimized()
                        return "Done -- the dashboard is down to the corner orb." if ok else \
                            "I tried to put the dashboard away, but it's still showing."
                    if dashboard_intent is DashboardIntent.SHOW:
                        ui_ = dashboard_bridge._ui
                        if ui_ is not None:
                            ui_.show_dashboard_view()
                        return "The dashboard is up on the PC."
                    return "The dashboard is on the PC screen; I left it as it is."
                if routed_intent is not None:
                    return _execute_deterministic_intent(routed_intent)
                if execution_plan is not None:
                    state.begin_plan(execution_plan.plan_id)

                    def execute_task(task):
                        state.begin_task(task.task_id)
                        return _execute_deterministic_intent(task.intent)

                    plan_result = PlanExecutor(execute_task).execute(execution_plan)
                    final_task_state = {
                        PlanStatus.SUCCESS: TaskState.COMPLETED,
                        PlanStatus.PARTIAL: TaskState.PARTIAL,
                        PlanStatus.FAILED: TaskState.FAILED,
                        PlanStatus.CANCELLED: TaskState.CANCELLED,
                    }[plan_result.status]
                    state.complete_plan(final_task_state)
                    return plan_result.message
                return _answer(text, source="telegram")
            finally:
                state.complete_request()

    return _handle


def main():
    from camera_feed import close_camera
    from desktop_control import release_input
    from diagnostics.runtime import configure_diagnostics
    from gesture import stop_gesture_control
    from release.runtime import crash_recovery
    from vision.runtime import configure_vision_manager

    from release.crash_recovery import system_boot_time
    launch_state = crash_recovery.begin_launch(boot_time=system_boot_time())
    state = StateManager()
    try:
        from memory_system.runtime import get_manager as get_memory_manager

        active_project = get_memory_manager().get_active_project()
        if active_project is not None:
            state.set_active_project(active_project.identifier)
    except Exception as exc:
        print(f"[memory] Couldn't restore active project context: {exc}")
    voice_manager = VoiceManager(LegacyVoiceBackend(), state)
    emergency_stop.register("speech", voice_manager.stop)
    emergency_stop.register("provider", provider_router.cancel_all)
    emergency_stop.register("camera", close_camera)
    emergency_stop.register("gesture", stop_gesture_control)
    emergency_stop.register("desktop_input", release_input)
    emergency_stop.register("automation", _cancel_automation)
    # 2026-07-15: Watch Mode + scheduler wiring. Watch Mode speaks through
    # the voice manager and dies with emergency stop; the scheduler announces
    # scheduled-routine results the same way.
    import watch_mode
    watch_mode.set_speaker(voice_manager.speak)
    emergency_stop.register("watch_mode", watch_mode.stop_watch_mode)
    # 2026-07-21 (audit #7): proactive vitals -- speaks up on sustained CPU/RAM
    # pressure, low battery, or near-exhausted Gemini budget. Reads only.
    import vitals_monitor
    vitals_monitor.set_speaker(voice_manager.speak)
    try:  # 2026-11-14: Claude Code announces finished coding jobs out loud
        import claude_worker
        claude_worker.set_speaker(voice_manager.speak)
        print(f"[claude] Claude Code: {claude_worker.executable() or 'not installed'}")
        if claude_worker.available():
            threading.Thread(target=claude_worker.check_login, name='claude-login-check', daemon=True).start()
    except Exception as exc:
        print(f'[claude] speaker not set: {exc}')
    emergency_stop.register("vitals", vitals_monitor.stop)
    ui = JarvisUI(state_manager=state)
    dashboard_bridge.set_ui(ui)
    try:
        import voice as _voice
        ui.set_talk_handler(_voice.trigger_wake)  # the companion's mic button
    except Exception as exc:
        print(f"[ui] mic button unavailable: {exc}")
    vision_manager = configure_vision_manager(state_manager=state)
    configure_diagnostics(voice_manager=voice_manager, vision_manager=vision_manager)
    emergency_stop.register("vision", vision_manager.stop)

    # 2026-07-21 (audit #2e): OS-level panic hotkey (Ctrl+Shift+Alt+K) bound to
    # the same emergency stop, so it works even if JARVIS is mid-action and
    # ignoring spoken commands. No-op if pynput isn't installed.
    import panic_hotkey
    panic_hotkey.start()  # daemon listener; stays armed across emergency stops
    tray = JarvisTray(on_quit=_make_on_quit(ui, state, voice_manager))

    def _tray_restart():
        from pathlib import Path as _P
        _P(__file__).with_name(".restart_request").touch()
    tray.set_actions({
        "open": lambda: ui.set_layout("panel", activate=True),
        "dashboard": lambda: ui.set_layout("full", activate=True),
        "talk": ui.talk,
        "restart": _tray_restart,
    })
    ui.set_tray(tray)  # the tray orb follows Jarvis's state too
    ui.set_command_handler(_make_typed_handler(ui, tray, state, voice_manager))

    # 2026-10-09 (live log: "started in safe mode after repeated unclean
    # exits"): the restart script had to force-kill JARVIS, which counts as a
    # crash, and three of those put it in safe mode (Telegram off). Now the
    # script drops a `.stop_request` file and JARVIS quits CLEANLY itself.
    def _watch_stop_request():
        import os as _os
        from pathlib import Path as _P
        flag = _P(__file__).with_name(".stop_request")
        restart_flag = _P(__file__).with_name(".restart_request")
        for stale in (flag, restart_flag):
            try:
                stale.unlink()  # a stale request from before this launch
            except Exception:
                pass
        while not _stop_event.is_set():
            restarting = restart_flag.exists()
            if flag.exists() or restarting:
                for f in (flag, restart_flag):
                    try:
                        f.unlink()
                    except Exception:
                        pass
                print("[main] " + ("Restart" if restarting else "Stop") + " requested -- shutting down cleanly.")
                global _EXIT_CODE
                if restarting and _os.environ.get("JARVIS_SUPERVISED"):
                    _EXIT_CODE = 75  # the watchdog relaunches us
                elif restarting:
                    # Relaunch a few seconds after we've exited (a detached helper).
                    import subprocess as _sp
                    vbs = str(_P(__file__).with_name("start_jarvis.vbs"))
                    try:
                        _sp.Popen(
                            ["cmd", "/c", "timeout", "/t", "6", "/nobreak", ">nul", "&", "wscript.exe", vbs],
                            creationflags=0x00000008 | 0x00000200,  # DETACHED_PROCESS | NEW_PROCESS_GROUP
                            close_fds=True,
                        )
                    except Exception as exc:
                        print(f"[main] Couldn't schedule the relaunch: {exc}")
                try:
                    import telegram_channel
                    telegram_channel.stop()
                except Exception:
                    pass
                _make_on_quit(ui, state, voice_manager)()
                try:
                    tray.stop()
                except Exception:
                    pass
                return
            _stop_event.wait(2)
    threading.Thread(target=_watch_stop_request, name="stop-request", daemon=True).start()
    try:
        import sleep_mode
        sleep_mode.start_scheduler(_stop_event)  # 2026-11-07: nightly review, 1-6 am when idle
        try:
            import game_mode
            game_mode.start_watcher(_stop_event)  # 2026-11-07: free RAM/VRAM while gaming
        except Exception as exc:
            print(f'[game] watcher not started: {exc}')
    except Exception as exc:
        print(f"[sleep] scheduler not started: {exc}")
    try:
        import semantic_memory
        semantic_memory.warm_up()  # 2026-10-23: no cold embed on the first question
    except Exception:
        pass

    # 2026-10-09: the Telegram channel runs even in safe mode -- it's how you
    # reach and fix JARVIS remotely when something is wrong.
    try:
        import telegram_channel
        if telegram_channel.start(_make_remote_handler(state)):
            print("[telegram] Remote channel started.")
    except Exception as exc:
        print(f"[telegram] Channel not started: {exc}")

    if launch_state.safe_mode:
        print("[recovery] JARVIS started in safe mode after repeated unclean exits; optional feeds are paused.")
        tray.notify("Safe mode: optional feeds are paused. Run the JARVIS self-check.")
    else:
        # 2026-07-10: live system stats replace the dashboard's demo ticker.
        import sysinfo
        sysinfo.start_ticker(ui)

        # 2026-07-11: live news list + market chart (the dashboard feeds fix).
        import feeds
        feeds.start_feeds(ui)

        # 2026-07-21: proactive vitals tick (CPU/RAM/battery/quota warnings).
        vitals_monitor.start()

        # 2026-11-23: market-hours stock scanner. Claude analyses, alerts go to
        # Telegram. Off unless TRADER_ENABLED=true and Alpaca keys are set.
        try:
            import trading_tools
            trading_tools.start_trader_service()
        except Exception as exc:
            print(f"[trader] Not started: {exc}")

        # 2026-07-21: index any pre-existing memory facts for semantic recall,
        # off the startup path (no-op if the embed model isn't available).
        def _backfill_semantic_memory():
            try:
                import semantic_memory
                n = semantic_memory.backfill()
                if n:
                    print(f"[memory] Semantic-indexed {n} existing fact(s).")
            except Exception as exc:
                print(f"[memory] Semantic backfill skipped: {exc}")
        threading.Thread(target=_backfill_semantic_memory, daemon=True).start()

        # 2026-10-08 ("teach it who you are"): copy any new lines from
        # profile/about_me.md into long-term memory (idempotent, off-thread).
        def _seed_profile():
            try:
                import user_profile
                n = user_profile.seed_memory()
                if n:
                    print(f"[memory] Learned {n} new fact(s) from profile/about_me.md.")
            except Exception as exc:
                print(f"[memory] Profile seeding skipped: {exc}")
        threading.Thread(target=_seed_profile, daemon=True).start()

        # 2026-07-21: warm the OCR engine off the startup path so the first
        # find_text/read isn't paying cold-start latency mid-task.
        def _warm_ocr():
            try:
                import ocr_tools
                ocr_tools.warm_up()
            except Exception:
                pass
        threading.Thread(target=_warm_ocr, daemon=True).start()

        # 2026-07-21 (cognitive layer): the "sleep pass" -- if it's been ~a day
        # since the last consolidation, tidy memory in the background (merge
        # duplicates, distil recent chats into durable facts). Local model only.
        def _sleep_pass():
            import time as _t
            _t.sleep(120)  # let startup settle first
            try:
                import mind
                if mind.should_consolidate():
                    print("[mind] " + mind.consolidate())
            except Exception as exc:
                print(f"[mind] consolidation skipped: {exc}")
        threading.Thread(target=_sleep_pass, daemon=True).start()

        # 2026-07-21: proactive suggester -- once, a few minutes in, offer the
        # user's usual routine for right now (Stark-style), if confident.
        def _proactive_once():
            import time as _t
            _t.sleep(180)
            try:
                import mind
                line = mind.proactive_suggestion()
                if line:
                    voice_manager.speak(line)
            except Exception:
                pass
        threading.Thread(target=_proactive_once, daemon=True).start()

        # 2026-07-21 (audit #2h): after login, offer the user's usual routine
        # once, if there's a confident time-of-day pattern. Delayed so it lands
        # after the greeting; only OFFERS, never auto-runs anything.
        def _workflow_startup_offer():
            import time as _t
            _t.sleep(45)
            try:
                import workflow_predictor
                workflow_predictor.startup_offer(voice_manager.speak)
            except Exception as exc:
                print(f"[workflow] startup offer skipped: {exc}")
        threading.Thread(target=_workflow_startup_offer, daemon=True).start()

        # 2026-07-11 (Block 20): restore reminders saved before the last shutdown.
        import reminders
        reminders.reload_pending()

        # 2026-07-15: time-scheduled routine execution (paused in safe mode,
        # same as the other optional background services).
        # 2026-10-08: scheduled results are also pushed to Telegram when set up.
        import scheduler
        scheduler.start_scheduler(speak=_speak_and_notify(voice_manager))

        # 2026-11-23: AgentOS -- durable background agent teams (agent_os_bridge.py).
        # Off the startup path: unfinished agent jobs resume in the background.
        # AGENTOS_ENABLED=0 in .env defers it until the first agents.* request.
        def _start_agents_runtime():
            import os as _os
            if _os.getenv("AGENTOS_ENABLED", "1") == "0":
                return
            try:
                import agent_os_bridge
                agent_os_bridge.start(speaker=_speak_and_notify(voice_manager))
            except Exception as exc:
                print(f"[agents] runtime not started: {exc}")
        threading.Thread(target=_start_agents_runtime, name="agentos-start", daemon=True).start()

        # (Telegram channel now starts above, outside safe mode.)

    performance_tracker.record_duration(
        MetricName.STARTUP, _STARTUP_STARTED, tags={"phase": "services_ready"}
    )

    def setup(icon):
        icon.visible = True
        threading.Thread(
            target=_supervised_voice_loop,
            args=(ui, tray, state, voice_manager),
            name="voice-loop",
            daemon=True,
        ).start()

    state.set_lifecycle(LifecycleState.READY, reason="services_constructed")
    threading.Thread(target=tray.run, args=(setup,), daemon=True).start()

    ui.run()  # blocks on the main thread until "Quit Jarvis" is clicked
    if not _stop_event.is_set():
        # 2026-11-07 (watchdog log: every launch since 11-01 "quit normally"
        # 15-40 s after start): the dashboard window closed -- its X button,
        # or WebView2 disposing itself -- WITHOUT a quit request. Before the
        # hard exit was added this left Jarvis running without a window;
        # the hard exit turned it into Jarvis dying. A closed window is not a
        # quit: keep listening (tray Quit / "quit" / Telegram still stop it).
        print("[main] The dashboard window closed, but nobody asked me to quit -- I'm still running (tray icon).")
        try:
            state.set_lifecycle(LifecycleState.RUNNING, reason="ui_window_closed")
        except Exception:
            pass
        threading.Thread(target=_restart_for_lost_window, name="ui-revive", daemon=True).start()
        _stop_event.wait()
    crash_recovery.mark_clean_exit()
    state.set_lifecycle(LifecycleState.SHUTTING_DOWN, reason="ui_runtime_stopped")


_EXIT_CODE = 0


def _restart_for_lost_window() -> None:
    """2026-11-14 (live log): the window died when Valorant started (twice on
    11-09, again on 11-11), and the orb stayed gone until the next reboot. The
    window can't be rebuilt in-process, so once no game is running, restart
    cleanly (the watchdog relaunches). At most once per 10 minutes, so a
    window that keeps dying can't cause a restart loop."""
    import time as _t
    from pathlib import Path as _P
    marker = _P(__file__).with_name(".ui_revive")
    try:
        if _t.time() - marker.stat().st_mtime < 600:
            print("[main] Window lost again within 10 minutes -- not restarting; use the tray to restart.")
            return
    except OSError:
        pass
    quiet_since = None
    while not _stop_event.wait(15):
        try:
            import game_mode
            gaming = game_mode.active() or bool(game_mode.running_games())
        except Exception:
            gaming = False
        if gaming:
            quiet_since = None
            continue
        quiet_since = quiet_since or _t.time()
        if _t.time() - quiet_since >= 60:
            try:
                marker.touch()
                _P(__file__).with_name(".restart_request").touch()
                print("[main] Restarting to bring the window back.")
            except OSError as exc:
                print(f"[main] Couldn't request a restart: {exc}")
            return


def _acquire_single_instance(timeout: float = 25.0) -> bool:
    """2026-11-01: one Jarvis at a time (two meant two voices answering).
    Waits a little so a restart can take over from the instance that's exiting."""
    import os as _os
    if _os.name != "nt":
        return True
    import ctypes
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, "Local\\JarvisAssistantMain")
    result = kernel32.WaitForSingleObject(handle, int(timeout * 1000))
    if result in (0, 0x80):  # WAIT_OBJECT_0 / WAIT_ABANDONED (previous one crashed)
        globals()["_INSTANCE_MUTEX"] = handle
        return True
    return False


def _enable_crash_dumps() -> None:
    """2026-11-01: Jarvis twice died with NOTHING in jarvis.log -- a native
    crash (audio / ONNX / WebView) kills Python before it can log. faulthandler
    writes the stack of every thread to logs/crash.log when that happens."""
    try:
        import faulthandler
        from pathlib import Path as _P
        crash_dir = _P(__file__).with_name("logs")
        crash_dir.mkdir(exist_ok=True)
        fh = open(crash_dir / "crash.log", "a", encoding="utf-8")
        import datetime as _dt
        fh.write(f"\n=== launch {_dt.datetime.now():%Y-%m-%d %H:%M:%S} ===\n")
        fh.flush()
        globals()["_CRASH_FILE"] = fh  # keep it open for the life of the process
        faulthandler.enable(file=fh, all_threads=True)
    except Exception as exc:
        print(f"[main] crash dumps unavailable: {exc}")


if __name__ == "__main__":
    import os as _os
    import sys as _sys
    _enable_crash_dumps()
    if not _acquire_single_instance():
        print("[main] Jarvis is already running -- this copy is exiting.")
        _sys.exit(0)
    try:  # 2026-11-07: own taskbar identity (Jarvis + orb), not "Python"
        import app_identity
        app_identity.set_process_app_id()
        app_identity.setup_in_background()
    except Exception as _exc:
        print(f"[app] identity: {_exc}")
    main()
    try:
        import logging as _logging
        _logging.shutdown()
    except Exception:
        pass
    # Hard exit: lingering daemon/audio threads must not keep the process
    # alive (the watchdog reads this code: 0 = quit, 75 = restart).
    _os._exit(_EXIT_CODE)
