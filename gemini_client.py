"""
Wires Jarvis's brain (Gemini) up to the tools in actions.py, assignments.py,
and google_services.py using Gemini's automatic function calling: Gemini
decides which function to call based on its docstring/type hints, the SDK
runs it locally, and the result is fed back in automatically.
"""

import threading
import time
from pathlib import Path

from google import genai
from google.genai import types

import config
from actions import (
    close_application,
    open_map,
    run_command,
    list_directory,
    pin_dashboard_to_corner,
    unpin_dashboard,
    close_dashboard_widget,
    close_all_dashboard_widgets,
    enter_kiosk_mode,
    exit_kiosk_mode,
    open_dashboard_widget,
    move_dashboard_widget,
    resize_dashboard_widget,
    show_website,
    play_video,
    search_files,
    delete_file,
)
from vision_tools import look_at_screen
from camera_tools import look_through_camera
from camera_feed import control_cursor_with_hand
from webtools import read_webpage, search_web, research_topic
from learning import learn_online
from automation_tools import (
    teach_routine,
    list_taught_routines,
    inspect_taught_routine,
    edit_taught_routine_step,
    approve_taught_routine,
    run_taught_routine,
    disable_taught_routine,
)
from ui_tools import configure_ui_setting, get_ui_settings
from diagnostics_tools import export_diagnostic_report, run_jarvis_self_check
from desktop_control import (
    get_screen_info,
    get_active_window,
    move_mouse,
    mouse_click,
    mouse_drag,
    mouse_scroll,
    type_text,
    press_keys,
)
from sysinfo import get_system_diagnostics
from briefing import get_daily_briefing
from scheduler import schedule_routine, list_scheduled_routines, cancel_scheduled_routine
from watch_mode import start_watch_mode, stop_watch_mode
from reminders import set_reminder, list_reminders, cancel_reminder
from power_mgr import lock_pc, sleep_pc, shutdown_pc, restart_pc, cancel_shutdown
from tools.priority import (
    close_camera,
    dismiss_dashboard,
    get_clipboard,
    get_datetime,
    media_control,
    open_application,
    open_camera,
    open_url,
    read_file,
    set_clipboard,
    show_dashboard,
    write_file,
)
from gesture import start_gesture_control, stop_gesture_control
from deep_research import start_background_research, get_research_status, stop_background_research
from news import get_news
from stocks import get_stock_quote
from assignments import get_assignments
from google_services import (
    get_calendar_events,
    create_calendar_event,
    edit_calendar_event,
    delete_calendar_event,
    get_recent_emails,
    compose_email,
    search_emails,
    delete_email,
)
from memory import (
    remember_fact,
    recall_facts,
    forget_fact,
    remember_procedure,
    recall_procedure,
    list_procedures,
    remember_preference,
    recall_preference,
    set_dashboard_preference,
    recall_dashboard_preference,
    remember_project,
    activate_project,
    recall_active_project,
    remember_correction,
    propose_memory_candidate,
    search_memory,
    view_memory,
    delete_memory,
)
from usage_tracker import check_usage, record_usage
from workflow_predictor import what_do_i_usually_do
from mind import remember_lesson, run_consolidation
from ui_task_runner import run_ui_steps
from ocr_tools import read_screen_text, find_text_on_screen
from skill_forge import build_and_run_script, list_skills, run_saved_skill
from demo_recorder import (
    start_demo_recording,
    stop_demo_recording,
    replay_demo,
    list_demos,
)
import context
import conversation_log
from prompts import PromptComposer

_prompt_composer = PromptComposer(Path(__file__).with_name("prompts"))
SYSTEM_INSTRUCTION = _prompt_composer.compose()

_client = genai.Client(api_key=config.GEMINI_API_KEY)

FAST_MODEL = "gemini-3.1-flash-lite"  # default -- fast and free, used for nearly everything
STRONG_MODEL = config.GEMINI_STRONG_MODEL  # only for questions that look like they need real reasoning

# 2026-07-10: a deliberately conservative heuristic for "this needs more than
# flash-lite" -- no extra API call to classify it (that would cost latency on
# every single turn, defeating the point). Biased toward false negatives
# (staying on the fast path) over false positives, since the fast path is the
# common case and should stay fast.
_HARD_KEYWORDS = (
    "why", "explain", "compare", "difference between", "pros and cons",
    "analyze", "debug", "figure out", "plan out", "walk me through",
    "which is better", "better than", "should i", "help me understand",
    "best way to", "reasoning", "think through",
    # creative asks benefit from the stronger model just as much as reasoning does
    "poem", "story about", "brainstorm", "come up with", "creative",
    "song about", "joke about", "write me a",
    # 2026-07-10: research/critical-thinking asks go strong too
    "research", "look into", "find out", "deep dive", "investigate",
    "prove", "disprove", "is it possible", "could it work", "feasible",
    "what do you think", "your opinion",
)


def _looks_hard(prompt: str) -> bool:
    text = prompt.lower()
    if len(prompt.split()) > 25:
        return True
    return any(kw in text for kw in _HARD_KEYWORDS)


_TOOLS = [
    open_application,
    close_application,
    open_url,
    open_map,
    show_dashboard,
    dismiss_dashboard,
    pin_dashboard_to_corner,
    unpin_dashboard,
    close_dashboard_widget,
    close_all_dashboard_widgets,
    enter_kiosk_mode,
    exit_kiosk_mode,
    open_dashboard_widget,
    move_dashboard_widget,
    resize_dashboard_widget,
    show_website,
    play_video,
    search_files,
    delete_file,
    look_at_screen,
    look_through_camera,
    open_camera,
    close_camera,
    control_cursor_with_hand,
    read_webpage,
    search_web,
    research_topic,
    learn_online,
    teach_routine,
    list_taught_routines,
    inspect_taught_routine,
    edit_taught_routine_step,
    approve_taught_routine,
    run_taught_routine,
    disable_taught_routine,
    configure_ui_setting,
    get_ui_settings,
    run_jarvis_self_check,
    export_diagnostic_report,
    get_screen_info,
    get_active_window,
    move_mouse,
    mouse_click,
    mouse_drag,
    mouse_scroll,
    type_text,
    press_keys,
    start_background_research,
    get_research_status,
    stop_background_research,
    media_control,
    start_gesture_control,
    stop_gesture_control,
    get_system_diagnostics,
    get_daily_briefing,
    schedule_routine,
    list_scheduled_routines,
    cancel_scheduled_routine,
    start_watch_mode,
    stop_watch_mode,
    set_reminder,
    list_reminders,
    cancel_reminder,
    lock_pc,
    sleep_pc,
    shutdown_pc,
    restart_pc,
    cancel_shutdown,
    get_clipboard,
    set_clipboard,
    what_do_i_usually_do,
    remember_lesson,
    run_consolidation,
    run_ui_steps,
    read_screen_text,
    find_text_on_screen,
    build_and_run_script,
    list_skills,
    run_saved_skill,
    start_demo_recording,
    stop_demo_recording,
    replay_demo,
    list_demos,
    get_news,
    get_stock_quote,
    run_command,
    read_file,
    write_file,
    list_directory,
    get_datetime,
    get_assignments,
    get_calendar_events,
    create_calendar_event,
    edit_calendar_event,
    delete_calendar_event,
    get_recent_emails,
    compose_email,
    search_emails,
    delete_email,
    remember_fact,
    recall_facts,
    forget_fact,
    remember_procedure,
    recall_procedure,
    list_procedures,
    remember_preference,
    recall_preference,
    set_dashboard_preference,
    recall_dashboard_preference,
    remember_project,
    activate_project,
    recall_active_project,
    remember_correction,
    propose_memory_candidate,
    search_memory,
    view_memory,
    delete_memory,
    check_usage,
]


def _seed_history() -> list:
    """Turns recent logged conversation turns into Content objects to seed
    a new chat with -- 2026-07-10: previously a restart wiped all
    conversation continuity, even though remembered facts/procedures
    survived it. Returns [] (a normal, empty history) on any failure --
    starting fresh beats crashing on startup."""
    try:
        turns = conversation_log.recent_turns()
        return [
            types.Content(role=role, parts=[types.Part(text=text)])
            for role, text in turns
        ]
    except Exception as e:
        print(f"[gemini_client] Couldn't load conversation history, starting fresh: {e}")
        return []


def _new_fast_chat():
    try:
        return _client.chats.create(
            model=FAST_MODEL,
            config=types.GenerateContentConfig(system_instruction=SYSTEM_INSTRUCTION, tools=_TOOLS),
            history=_seed_history(),
        )
    except TypeError:
        # defensive fallback in case the installed google-genai version doesn't
        # support seeding history this way -- degrade to a fresh chat rather
        # than crash Jarvis on startup over a continuity nice-to-have.
        print("[gemini_client] This google-genai version doesn't support history= -- starting fresh.")
        return _client.chats.create(
            model=FAST_MODEL,
            config=types.GenerateContentConfig(system_instruction=SYSTEM_INSTRUCTION, tools=_TOOLS),
        )


_chat = _new_fast_chat()


def _generation_config(request: str):
    return types.GenerateContentConfig(
        system_instruction=_prompt_composer.compose(request),
        tools=_TOOLS,
    )


def _resync_chat() -> None:
    """Rebuilds the fast chat from the (now up-to-date) conversation log.
    Only called after an escalated turn, so the fast path doesn't miss what
    was just discussed on a strong-model turn. 2026-07-10: deliberately a
    full rebuild from the single source of truth (conversation_log) rather
    than trying to manually splice one exchange into a live Chat object's
    internal state -- that kind of poking at SDK internals is exactly the
    sort of fragile state-juggling that risks Jarvis randomly breaking,
    which was an explicit thing to avoid."""
    global _chat
    try:
        _chat = _new_fast_chat()
    except Exception as e:
        print(f"[gemini_client] Couldn't resync the fast chat after an escalated turn: {e}")


def _is_transient(e: Exception) -> bool:
    """A brief "servers are overloaded" blip (503/UNAVAILABLE) is usually
    gone within a couple seconds -- worth one quiet retry before treating it
    as a real failure, unlike a quota/auth error which won't fix itself."""
    text = str(e).lower()
    return "503" in text or "unavailable" in text or "overloaded" in text


def _ask_fast(prompt: str) -> str:
    annotated = f"{context.snapshot(prompt)}\n{prompt}"
    try:
        response = _chat.send_message(annotated, config=_generation_config(prompt))
    except Exception as e:
        if not _is_transient(e):
            raise
        print(f"[gemini_client] Transient error ({e}) -- retrying once after a short pause.")
        time.sleep(2)
        response = _chat.send_message(annotated, config=_generation_config(prompt))
    record_usage(response)  # logs real token counts for check_usage's estimate
    return response.text or "I'm not sure how to respond to that."


def _ask_strong(prompt: str) -> str:
    """One-off call to a stronger model for a question that looks like it
    needs real reasoning -- 2026-07-10. Deliberately stateless (built fresh
    from conversation_log each time) rather than a second long-lived Chat
    object running alongside the fast one -- keeping two live chats in sync
    is real complexity for real breakage risk, which isn't worth it for an
    occasional escalation. Falls back to the fast model on any failure so a
    problem with the stronger tier (quota, availability, etc.) never leaves
    Jarvis silent."""
    try:
        history = _seed_history()
        annotated = f"{context.snapshot(prompt)}\n{prompt}"
        contents = history + [types.Content(role="user", parts=[types.Part(text=annotated)])]
        # named gen_config (not `config`) -- this module also has a
        # module-level `import config` (config.py) that must stay reachable
        gen_config = _generation_config(prompt)
        # 2026-07-17 latency fix (live-verified 5-10s turns): the strong tier
        # used to retry a transient 503 after a 2s sleep -- THREE round-trips
        # before the user heard anything (strong, sleep+strong, then fast).
        # The strong tier already has a fallback (the fast model), so fail
        # straight to it instead of retrying. The fast path keeps its single
        # retry because it's the last resort before an error message.
        response = _client.models.generate_content(model=STRONG_MODEL, contents=contents, config=gen_config)
        record_usage(response)
        return response.text or "I'm not sure how to respond to that."
    except Exception as e:
        # 2026-07-10 fix (log-verified): when the strong model is
        # misconfigured/unavailable (404 NOT_FOUND), every single "hard"
        # question was paying a doomed extra API round-trip before falling
        # back. A permanent-looking failure now disables escalation for the
        # rest of the process instead of retrying it forever.
        global _strong_model_disabled, _strong_disabled_until
        text = str(e).lower()
        if "404" in text or "not_found" in text or "not found" in text:
            _strong_model_disabled = True
            print(f"[gemini_client] {STRONG_MODEL} doesn't exist for this API key -- disabling escalation until restart. Set GEMINI_STRONG_MODEL in .env to a valid model.")
        elif "429" in text or "resource_exhausted" in text or "quota" in text:
            # 2026-07-15 bug fix (log-verified: hours of doomed strong-model
            # calls on 07-12 and 07-14): only 404 disabled escalation, so once
            # the DAILY free-tier quota was gone, every hard question still
            # paid a failed round-trip before falling back. A per-DAY quota
            # error now disables escalation until local midnight; a per-minute
            # one backs off for two minutes.
            import datetime as _dt
            if "perday" in text.replace("_", "").replace("-", "") or "per day" in text:
                now = _dt.datetime.now()
                midnight = (now + _dt.timedelta(days=1)).replace(hour=0, minute=0, second=5, microsecond=0)
                _strong_disabled_until = time.time() + (midnight - now).total_seconds()
                print(f"[gemini_client] {STRONG_MODEL} daily quota exhausted -- escalation paused until midnight.")
            else:
                _strong_disabled_until = time.time() + 120
                print(f"[gemini_client] {STRONG_MODEL} rate-limited -- escalation paused for two minutes.")
        print(f"[gemini_client] Escalation to {STRONG_MODEL} failed ({e}) -- using the fast model for this turn instead.")
        return _ask_fast(prompt)


_strong_model_disabled = False
_strong_disabled_until = 0.0  # 2026-07-15: quota-based escalation pause (see _ask_strong)
# 2026-07-10: ask() can now be reached from two threads at once (the voice
# session loop AND the shell's typed-command handler). The google-genai chat
# object isn't documented as thread-safe, and interleaving two conversations
# into one shared history would garble it even if it were -- serialize turns.
_ask_lock = threading.Lock()
_cancel_event = threading.Event()


def cancel_active_requests() -> None:
    """Discard any provider response that completes after an emergency stop."""
    _cancel_event.set()


def ask(prompt: str) -> str:
    # Block 18 local tier: answer trivial intents (time/date/system status)
    # with no API call at all, saving a Gemini request for things that need it.
    import router
    local = router.try_local(prompt)
    if local is not None:
        print("[router] Answered locally (no API call).")
        conversation_log.log_turn("user", prompt)
        conversation_log.log_turn("model", local)
        return local

    # 2026-07-16 Tier 1: hand easy, provably tool-free turns to the local
    # Ollama model BEFORE spending a Gemini request. `_looks_hard` is passed in
    # (rather than imported by router) to keep the dependency one-directional.
    local_reply = router.try_local_model(prompt, is_hard=_looks_hard(prompt))
    if local_reply is not None:
        print("[router] Answered with the local model (no Gemini request).")
        conversation_log.log_turn("user", prompt)
        conversation_log.log_turn("model", local_reply)
        return local_reply

    with _ask_lock:
        # 2026-07-15 bug fix: the clear used to happen before acquiring the
        # lock, so a typed command entering ask() could wipe an emergency-stop
        # cancel meant for the voice request already in flight. Clearing only
        # once we own the turn keeps a pending cancel scoped to its request.
        _cancel_event.clear()
        return _ask_locked(prompt)


def _ask_locked(prompt: str) -> str:
    try:
        escalate = (
            _looks_hard(prompt)
            and not _strong_model_disabled
            and time.time() >= _strong_disabled_until
        )
        if escalate:
            print(f"[gemini_client] '{prompt}' looks like it needs real reasoning -- escalating to {STRONG_MODEL}.")
        reply = _ask_strong(prompt) if escalate else _ask_fast(prompt)
        if _cancel_event.is_set():
            return "Cancelled."

        # Log the RAW prompt (not the context-annotated version -- that line
        # is regenerated fresh every call and would just be stale noise if
        # replayed into a future session's seeded history).
        conversation_log.log_turn("user", prompt)
        conversation_log.log_turn("model", reply)

        if escalate:
            _resync_chat()  # catch the fast path up on what the strong model just said

        return reply
    except Exception as e:
        return _friendly_error(e, prompt)


def _friendly_error(e: Exception, prompt: str = "") -> str:
    """Turns raw API exceptions into something short enough to actually say
    out loud, instead of reading a giant JSON error blob through the speakers.
    2026-07-15: takes the original prompt so the quota branch can hand it to
    the local Ollama fallback."""
    message = str(e)
    lower = message.lower()

    if "resource_exhausted" in lower or "429" in message or "quota" in lower:
        # 2026-07-15: before apologizing, try the local Ollama model (no
        # tools, but a real answer beats a quota lecture). Returns None if
        # Ollama isn't installed/running, in which case the old message
        # stands. See providers/ollama/provider.py.
        try:
            import router
            from providers.ollama import generate_text

            if router.chat_model_ready():  # 404-safe: only if a chat model is pulled
                local_reply = generate_text(
                    "(Answer conversationally; you can't use tools right now.)\n" + prompt
                ) if prompt else None
                if local_reply:
                    print("[gemini_client] Gemini quota exhausted -- answered with the local model instead.")
                    return local_reply
        except Exception as exc:
            print(f"[gemini_client] Local fallback unavailable ({exc}).")
        return (
            "I've hit my Gemini API quota, so I can't think right now. "
            "Check your Google Cloud Console quota page, or just try again "
            "in a bit."
        )
    if "401" in message or "403" in message or "api_key_invalid" in lower or "permission" in lower:
        return "There's a problem with my API key — check the .env file."
    if "timeout" in lower or "deadline" in lower:
        return "That request timed out. Mind trying again?"

    print(f"[gemini_client] Full error: {message}")
    return f"I ran into an error talking to Gemini: {type(e).__name__}."
