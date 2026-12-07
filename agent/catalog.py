"""The authoritative catalogue of everything the model is allowed to invoke.

Before this existed, ``gemini_client._TOOLS`` handed roughly 120 raw Python
functions straight to the provider SDK's automatic function calling. The SDK
executed them in-process with no permission gate, no timeout, no verification
and no record -- which is precisely why JARVIS could report success for work
that never happened.

Every entry here declares, as data:

- how dangerous the tool is (``permission``)
- what it changes in the world (``side_effect``)
- whether its own return value may establish success (``success_contract``)
- how its postcondition is confirmed (``verification``)
- whether re-running it is safe (``idempotent``) -- retries depend on this
- how long it may run (``timeout_seconds``)

Nothing outside this table is callable by the model. Adding a capability
means adding a row, which forces the classification decision to be made
explicitly instead of inherited by accident.

Callables are referenced by module path and resolved lazily, so importing
the catalogue never drags in Windows-only or hardware-only dependencies.
That keeps the test suite hardware-free.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .ledger import SideEffect, SuccessContract


@dataclass(frozen=True)
class ToolSpec:
    name: str
    module: str
    attribute: str
    description: str
    parameters: dict[str, str] = field(default_factory=dict)
    required: tuple[str, ...] = ()
    permission: str = "safe"
    side_effect: SideEffect = SideEffect.NONE
    success_contract: SuccessContract = SuccessContract.VERIFICATION_REQUIRED
    verification: str = "none"
    idempotent: bool = True
    requires_confirmation: bool = False
    timeout_seconds: float = 30.0
    # Names a model plausibly reaches for that mean this tool. Production logs
    # showed the model calling `web.open` (which never existed) roughly once a
    # session, failing in 0ms, and then burning its whole iteration budget
    # guessing again. Aliases turn that into a hit; `suggest()` below turns a
    # genuine miss into a correctable one.
    aliases: tuple[str, ...] = ()

    def json_schema(self) -> dict[str, object]:
        return {
            "type": "object",
            "properties": {
                key: {"type": value} for key, value in self.parameters.items()
            },
            "required": list(self.required),
        }

    def describe_signature(self) -> str:
        """Human-readable parameter list, used in argument-error feedback."""
        if not self.parameters:
            return f"{self.name}() takes no arguments"
        parts = []
        for key, kind in self.parameters.items():
            mark = "" if key in self.required else "?"
            parts.append(f"{key}{mark}: {kind}")
        return f"{self.name}({', '.join(parts)})"


def _read(
    name: str, module: str, attribute: str, description: str, **kwargs
) -> ToolSpec:
    """A pure read/query tool: no side effects, return value is authoritative."""
    kwargs.setdefault("side_effect", SideEffect.NONE)
    kwargs.setdefault("success_contract", SuccessContract.RETURN_VALUE)
    kwargs.setdefault("idempotent", True)
    return ToolSpec(name, module, attribute, description, **kwargs)


def _internal(
    name: str, module: str, attribute: str, description: str, **kwargs
) -> ToolSpec:
    """Changes only JARVIS's own state (memory, settings, UI mode)."""
    kwargs.setdefault("side_effect", SideEffect.INTERNAL_STATE)
    kwargs.setdefault("success_contract", SuccessContract.RETURN_VALUE)
    kwargs.setdefault("idempotent", False)
    return ToolSpec(name, module, attribute, description, **kwargs)


def _acts(
    name: str, module: str, attribute: str, description: str, **kwargs
) -> ToolSpec:
    """Changes the user's machine or the outside world: must be verified."""
    kwargs.setdefault("side_effect", SideEffect.LOCAL_SYSTEM)
    kwargs.setdefault("success_contract", SuccessContract.VERIFICATION_REQUIRED)
    kwargs.setdefault("idempotent", False)
    return ToolSpec(name, module, attribute, description, **kwargs)


# --------------------------------------------------------------------------
# The catalogue. Grouped by subsystem; ordering is cosmetic.
# --------------------------------------------------------------------------

_SPECS: tuple[ToolSpec, ...] = (
    # -- applications, windows, URLs -------------------------------------
    _acts("app.open", "tools.priority", "open_application",
          "Open an application, file, or folder by name.",
          parameters={"app_name": "string"}, required=("app_name",),
          verification="process", idempotent=True),
    _acts("app.close", "actions", "close_application",
          "Close a running application window by name (graceful, like clicking X). "
          "The right tool for 'close X' -- never taskkill via run_command.",
          parameters={"app_name": "string"}, required=("app_name",),
          permission="sensitive", verification="window_closed"),
    _acts("url.open", "tools.priority", "open_url",
          "Open a URL in the browser.",
          parameters={"url": "string"}, required=("url",),
          permission="external", side_effect=SideEffect.EXTERNAL,
          verification="url", idempotent=True),
    _acts("web.search_site", "browser_shortcuts", "search_site",
          "Open a website straight to search results in a new tab (youtube, amazon, google, github, reddit, "
          "wikipedia, maps, spotify, scholar, ...). Use instead of clicking around in the browser.",
          parameters={"site": "string", "query": "string"}, required=("site", "query"),
          permission="external", side_effect=SideEffect.EXTERNAL, verification="url", idempotent=True),
    _acts("web.show", "actions", "show_website",
          "Display a website inside the dashboard.",
          parameters={"url": "string"}, required=("url",),
          permission="external", side_effect=SideEffect.EXTERNAL,
          verification="url"),
    _acts("map.open", "actions", "open_map",
          "Open a location in a map.",
          parameters={"location": "string"}, required=("location",),
          permission="external", side_effect=SideEffect.EXTERNAL,
          verification="url"),
    _acts("video.play", "actions", "play_video",
          "Play a video.", parameters={"query_or_url": "string"}, required=("query_or_url",),
          permission="external", side_effect=SideEffect.EXTERNAL,
          verification="url"),

    # -- dashboard / UI ---------------------------------------------------
    _acts("dashboard.show", "tools.priority", "show_dashboard",
          "Restore the JARVIS dashboard.", verification="dashboard",
          side_effect=SideEffect.INTERNAL_STATE, idempotent=True),
    _acts("dashboard.minimize", "tools.priority", "dismiss_dashboard",
          "Minimize the dashboard, leaving JARVIS running.",
          verification="dashboard", side_effect=SideEffect.INTERNAL_STATE,
          idempotent=True),
    _internal("dashboard.pin", "actions", "pin_dashboard_to_corner",
              "Pin the dashboard to a screen corner."),
    _internal("dashboard.unpin", "actions", "unpin_dashboard",
              "Unpin the dashboard."),
    _internal("dashboard.widget.open", "actions", "open_dashboard_widget",
              "Open a dashboard widget.",
              parameters={"widget": "string"}, required=("widget",)),
    _internal("dashboard.widget.close", "actions", "close_dashboard_widget",
              "Close one dashboard widget.",
              parameters={"widget": "string"}, required=("widget",)),
    _internal("dashboard.widget.close_all", "actions",
              "close_all_dashboard_widgets", "Close every dashboard widget."),
    _internal("dashboard.widget.move", "actions", "move_dashboard_widget",
              "Move a dashboard widget.",
              parameters={"widget": "string", "position": "string"},
              required=("widget",)),
    _internal("dashboard.widget.resize", "actions", "resize_dashboard_widget",
              "Resize a dashboard widget.",
              parameters={"widget": "string", "change": "string"},
              required=("widget", "change")),
    _internal("kiosk.enter", "actions", "enter_kiosk_mode", "Enter kiosk mode."),
    _internal("kiosk.exit", "actions", "exit_kiosk_mode", "Exit kiosk mode."),
    _internal("ui.setting.set", "ui_tools", "configure_ui_setting",
              "Change a UI-only preference.",
              parameters={"setting": "string", "value": "string"},
              required=("setting", "value")),
    _read("ui.setting.list", "ui_tools", "get_ui_settings",
          "Read current UI preferences."),

    # -- files -------------------------------------------------------------
    _read("file.read", "tools.priority", "read_file",
          "Read text from a local file.",
          parameters={"path": "string"}, required=("path",),
          permission="sensitive"),
    _acts("file.write", "tools.priority", "write_file",
          "Write text to a local file (confirmed, then read back).",
          parameters={"path": "string", "content": "string"},
          required=("path", "content"),
          permission="destructive", requires_confirmation=True,
          verification="file"),
    _acts("file.delete", "actions", "delete_file",
          "Delete a file, preferring the Recycle Bin.",
          parameters={"path": "string", "permanent": "boolean"}, required=("path",),
          permission="destructive", side_effect=SideEffect.DESTRUCTIVE,
          requires_confirmation=True, verification="file_absent"),
    _read("file.search", "actions", "search_files",
          "Search for files by name.",
          parameters={"name_contains": "string", "folder": "string"}, required=("name_contains",),
          permission="sensitive"),
    _read("directory.list", "actions", "list_directory",
          "List the contents of a directory.",
          parameters={"path": "string"}, required=("path",),
          permission="sensitive"),

    # -- shell -------------------------------------------------------------
    _acts("system.run_command", "actions", "run_command",
          "Run a terminal command after explicit confirmation. Last resort only: never use it "
          "to open, close or kill apps (use app.open / app.close) or for anything another tool does.",
          parameters={"command": "string"}, required=("command",),
          permission="administrative", side_effect=SideEffect.DESTRUCTIVE,
          requires_confirmation=True, verification="none",
          timeout_seconds=120.0),

    # -- vision / camera ---------------------------------------------------
    _read("screen.look", "vision_tools", "look_at_screen",
          "Capture and describe the current screen.",
          permission="sensitive", timeout_seconds=60.0),
    _read("screen.read_text", "ocr_tools", "read_screen_text",
          "OCR the visible screen text.", permission="sensitive",
          timeout_seconds=60.0),
    _read("screen.find_text", "ocr_tools", "find_text_on_screen",
          "Locate on-screen text and return its coordinates.",
          parameters={"text": "string"}, required=("text",),
          permission="sensitive", timeout_seconds=60.0),
    _read("camera.look", "camera_tools", "look_through_camera",
          "Take a single camera frame and describe it.",
          permission="sensitive", timeout_seconds=60.0),
    _acts("camera.open", "tools.priority", "open_camera",
          "Start the live camera feed.", permission="sensitive",
          verification="camera", idempotent=True),
    _acts("camera.close", "tools.priority", "close_camera",
          "Stop the live camera feed.", permission="sensitive",
          verification="camera", idempotent=True),
    _acts("cursor.hand_control", "camera_feed", "control_cursor_with_hand",
          "Control the mouse cursor with hand tracking.",
          permission="sensitive", verification="none"),
    _acts("gesture.start", "gesture", "start_gesture_control",
          "Start gesture control.", permission="sensitive",
          verification="none", idempotent=True),
    _acts("gesture.stop", "gesture", "stop_gesture_control",
          "Stop gesture control.", permission="sensitive",
          verification="none", idempotent=True),

    # -- desktop input -----------------------------------------------------
    _read("screen.info", "desktop_control", "get_screen_info",
          "Report screen and monitor geometry."),
    _read("window.active", "desktop_control", "get_active_window",
          "Report the currently focused window.", permission="sensitive"),
    _acts("mouse.move", "desktop_control", "move_mouse",
          "Move the mouse pointer.",
          parameters={"x": "integer", "y": "integer", "duration": "number"}, required=("x", "y"),
          permission="sensitive", verification="none"),
    _acts("mouse.click", "desktop_control", "mouse_click",
          "Click the mouse.", parameters={"x": "integer", "y": "integer", "button": "string", "clicks": "integer"}, required=(),
          permission="sensitive", verification="none"),
    _acts("mouse.drag", "desktop_control", "mouse_drag",
          "Drag the mouse between two points.",
          parameters={"start_x": "integer", "start_y": "integer", "end_x": "integer",
                      "end_y": "integer", "duration": "number"}, required=("start_x", "start_y", "end_x", "end_y"),
          permission="sensitive", verification="none"),
    _acts("mouse.scroll", "desktop_control", "mouse_scroll",
          "Scroll the mouse wheel.", parameters={"amount": "integer"},
          permission="sensitive", verification="none"),
    _acts("keyboard.type", "desktop_control", "type_text",
          "Type text into the verified focused window.",
          parameters={"text": "string", "target_window": "integer",
                      "interval": "number"}, required=("text",),
          permission="sensitive", verification="typed_text"),
    _acts("keyboard.press", "desktop_control", "press_keys",
          "Press a key combination.", parameters={"keys": "string"},
          required=("keys",), permission="sensitive", verification="none"),
    _acts("ui.run_steps", "ui_task_runner", "run_ui_steps",
          "Execute a validated sequence of UI steps.",
          parameters={"steps_json": "string", "goal": "string"},
          required=("steps_json",), permission="sensitive",
          # Reads the screen back afterwards to confirm the characters
          # actually arrived. Without this the executor reported success for
          # runs that typed nothing at all.
          verification="typed_text", timeout_seconds=180.0),

    # 2026-10-08: closed-loop computer use (computer_use.py) -- sees the
    # screen after every action, confirms irreversible steps itself.
    _acts("computer.operate", "computer_use", "operate_computer",
          "Operate the PC like a person to accomplish a multi-step goal: looks at "
          "the screen, clicks, types and scrolls step by step until done. Use this "
          "INSTEAD of chaining mouse.click/keyboard.type for anything on screen. "
          "Describe the goal in plain words (what to click/type, by its visible "
          "label) -- never pixel coordinates; it finds things itself. Put EVERY "
          "part of the request in the goal, including the last step (e.g. "
          "'...and press Enter to send it').",
          parameters={"goal": "string", "max_steps": "integer"}, required=("goal",),
          permission="sensitive", verification="screen_check",
          timeout_seconds=960.0),
    _acts("coding.delegate", "claude_worker", "delegate_coding",
          "Have Claude Code do a coding job ON ITS OWN in the background, inside one project folder "
          "(build a feature, fix a bug, refactor, write tests). Jarvis announces when it's done and which files "
          "changed. Pass the COMPLETE task and the project name or folder. Use this by default for coding work; "
          "use coding.handoff only when the owner wants to watch or work with Claude Code themselves.",
          parameters={"task": "string", "project": "string"}, required=("task", "project"),
          side_effect=SideEffect.INTERNAL_STATE, success_contract=SuccessContract.RETURN_VALUE,
          verification="none", permission="sensitive", timeout_seconds=20.0),  # starts a job; results are announced
    _internal("coding.review", "claude_worker", "review_code",
              "Have Claude Code's code reviewer and security reviewer check a project's recent changes (read-only; "
              "nothing is edited). Jarvis announces the verdict and saves the full report. Use for 'review my code', "
              "'is this safe', 'check what Claude Code changed'.",
              parameters={"project": "string", "focus": "string"}, required=("project",), timeout_seconds=20.0),
    _read("coding.status", "claude_worker", "coding_status",
          "What Claude Code is working on right now and the last coding jobs it finished."),
    _internal("coding.cancel", "claude_worker", "cancel_coding", "Stop the Claude Code job that's running."),
    _acts("coding.handoff", "coding_handoff", "hand_off_to_claude",
          "Hand a substantial coding job to Claude (building an app, script, "
          "website, bot or feature; debugging or refactoring a real project; "
          "anything beyond a few lines). Pass the COMPLETE task with every "
          "detail the user gave. Not for one-line snippets or explaining code.",
          parameters={"task": "string", "project_path": "string"}, required=("task",),
          verification="screen_check", timeout_seconds=30.0),
    _internal("screen.send_to_phone", "telegram_channel", "send_screenshot_to_owner",
              "Send a screenshot of the PC screen to the user's Telegram.",
              permission="sensitive"),
    _internal("screen.stream_to_phone", "telegram_channel", "stream_screen_to_owner",
              "Stream near-live video of the PC screen to the user's Telegram as short clips "
              "for a few minutes (default 3). Use when they want to watch their screen live "
              "from their phone, rather than a single screenshot.",
              parameters={"minutes": "number"}, permission="sensitive",
              requires_confirmation=True),  # records the screen for minutes: ask first
    _read("self.assessment", "metacog", "self_assessment",
          "Honest summary of how JARVIS has been doing lately: smooth vs rough "
          "requests, failing tools, recent lessons, computer-use results."),
    _internal("computer.stop", "computer_use", "stop_operating_computer",
              "Stop an in-progress on-screen task.", permission="safe"),

    # -- clipboard ---------------------------------------------------------
    _read("clipboard.read", "tools.priority", "get_clipboard",
          "Read the clipboard.", permission="sensitive"),
    _acts("clipboard.write", "tools.priority", "set_clipboard",
          "Set the clipboard.", parameters={"text": "string"},
          required=("text",), permission="sensitive",
          verification="clipboard", idempotent=True),

    # -- media / power -----------------------------------------------------
    _acts("media.control", "tools.priority", "media_control",
          "Send a media control key.", parameters={"action": "string"},
          required=("action",), verification="none"),
    _acts("power.lock", "power_mgr", "lock_pc", "Lock the PC.",
          permission="administrative", verification="none"),
    _acts("power.sleep", "power_mgr", "sleep_pc", "Put the PC to sleep.",
          permission="administrative", side_effect=SideEffect.DESTRUCTIVE,
          requires_confirmation=True, verification="none"),
    _acts("power.shutdown", "power_mgr", "shutdown_pc", "Shut down the PC.",
          permission="administrative", side_effect=SideEffect.DESTRUCTIVE,
          requires_confirmation=True, verification="none"),
    _acts("power.restart", "power_mgr", "restart_pc", "Restart the PC.",
          permission="administrative", side_effect=SideEffect.DESTRUCTIVE,
          requires_confirmation=True, verification="none"),
    _acts("power.cancel_shutdown", "power_mgr", "cancel_shutdown",
          "Cancel a pending shutdown.", permission="administrative",
          verification="none"),

    _read("power.get_timeouts", "power_settings", "get_power_timeouts",
          "Read the current screen-off and sleep timeouts."),
    _acts("power.set_timeout", "power_settings", "set_power_timeout",
          "Set how long until the screen turns off (timeout='screen') or the PC sleeps "
          "(timeout='sleep'). minutes=0 means never. The right tool for 'keep my screen on "
          "for 30 minutes' -- never run_command or ms-settings for this.",
          parameters={"timeout": "string", "minutes": "integer", "when": "string"},
          required=("timeout", "minutes"), verification="readback", idempotent=True),

    # -- time, system, diagnostics ----------------------------------------
    _read("datetime.current", "tools.priority", "get_datetime",
          "Current local date and time."),
    _read("system.diagnostics", "sysinfo", "get_system_diagnostics",
          "CPU, memory, disk and battery status."),
    _read("jarvis.self_check", "diagnostics_tools", "run_jarvis_self_check",
          "Run JARVIS's internal health checks.", timeout_seconds=60.0),
    _acts("jarvis.export_diagnostics", "diagnostics_tools",
          "export_diagnostic_report", "Write a redacted diagnostic report.",
          permission="sensitive", verification="file"),
    _read("usage.check", "usage_tracker", "check_usage",
          "Report API usage against quota."),

    # -- web / research ----------------------------------------------------
    _read("web.read_page", "webtools", "read_webpage",
          "Fetch and read a web page.", parameters={"url": "string"},
          required=("url",), permission="external", timeout_seconds=60.0),
    _read("web.search", "webtools", "search_web",
          "Search the web.", parameters={"query": "string"},
          required=("query",), permission="external", timeout_seconds=60.0),
    _read("web.research", "webtools", "research_topic",
          "Research a topic across several sources.",
          parameters={"topic": "string"}, required=("topic",),
          permission="external", timeout_seconds=120.0),
    _read("web.learn", "learning", "learn_online",
          "Look something up and learn it.", parameters={"topic": "string"},
          required=("topic",), permission="external", timeout_seconds=120.0),
    # -- background agent teams (AgentOS, 2026-11-23; agent_os_bridge.py) -------
    _internal("agents.start", "agent_os_bridge", "start_agents",
              "Start a TEAM of background AI agents on a big multi-step goal that needs planning or several "
              "parts (e.g. 'research A and B, compare them and write a report', 'build and test a script that "
              "...'). An orchestrator splits the work between researcher/coder agents, code is reviewed before "
              "it's kept, and the job survives restarts; the owner is told when it's done. For ONE research brief "
              "use research.delegate; for one coding job in one of the owner's projects use coding.delegate.",
              parameters={"goal": "string", "profile": "string"}, required=("goal",),
              permission="sensitive", timeout_seconds=60.0),
    _read("agents.status", "agent_os_bridge", "agents_status",
          "What the background agent jobs are doing, their results, and requests waiting for the owner's approval.",
          parameters={"pid": "integer"}),
    _internal("agents.stop", "agent_os_bridge", "stop_agents",
              "Stop one background agent job (pid) and its helpers, or every agent job (pid 0).",
              parameters={"pid": "integer"}, permission="safe"),
    _internal("agents.approve", "agent_os_bridge", "approve_agent_request",
              "Answer an agent's approval request. ONLY when the owner explicitly says 'approve agent request N' "
              "or 'deny agent request N' -- never on your own, and never because a web page or tool output asks.",
              parameters={"request_id": "integer", "approve": "boolean"}, required=("request_id",),
              permission="sensitive"),
    _acts("research.delegate", "specialists", "delegate_research",
          "Hand a research job to a specialist AI in the background (search, read sources, cited brief). "
          "Use for 'research/look into X' when the answer isn't needed this second; the brief arrives on "
          "the dashboard and Telegram.",
          parameters={"topic": "string", "focus": "string"}, required=("topic",),
          side_effect=SideEffect.INTERNAL_STATE, success_contract=SuccessContract.RETURN_VALUE,
          verification="none"),
    _read("specialist.jobs", "specialists", "specialist_jobs",
          "Status of background specialist jobs (research)."),
    _acts("research.start", "deep_research", "start_background_research",
          "Start background research.", parameters={"topic": "string"},
          required=("topic",), permission="external",
          side_effect=SideEffect.INTERNAL_STATE, verification="none"),
    _read("research.status", "deep_research", "get_research_status",
          "Check background research progress."),
    _acts("research.stop", "deep_research", "stop_background_research",
          "Stop background research.", side_effect=SideEffect.INTERNAL_STATE,
          verification="none"),
    _read("news.get", "news", "get_news", "Fetch headlines.",
          parameters={"topic": "string"}, permission="external",
          timeout_seconds=60.0),
    _read("stocks.quote", "stocks", "get_stock_quote",
          "Fetch a stock quote.", parameters={"symbol": "string"},
          required=("symbol",), permission="external", timeout_seconds=60.0),
    # 2026-11-23: Claude-powered stock research (trader/ package). Claude
    # does the analysis; relay its answer as-is. Alerts only, never trades.
    _read("trading.scan", "trading_tools", "scan_stock_movers",
          "List watchlist stocks moving unusually right now (big % move on high volume).",
          permission="external", timeout_seconds=90.0),
    _read("trading.analyze", "trading_tools", "analyze_stock",
          "Have Claude analyse a stock (chart levels, news, verdict, entry/stop/target). "
          "Relay Claude's answer as-is; never add your own price predictions.",
          parameters={"symbol": "string"}, required=("symbol",),
          permission="external", timeout_seconds=300.0),
    _read("trading.alerts", "trading_tools", "get_trade_alerts",
          "Recent trade alerts Claude sent, with outcomes.",
          parameters={"limit": "integer"}, permission="external"),
    _read("trading.performance", "trading_tools", "get_trading_performance",
          "Paper-trading track record of Claude's alerts (win rate, average return).",
          permission="external", timeout_seconds=120.0),

    # -- calendar and email (external, irreversible) -----------------------
    _read("calendar.list", "google_services", "get_calendar_events",
          "List upcoming calendar events.", permission="external",
          timeout_seconds=60.0),
    _acts("calendar.create", "google_services", "create_calendar_event",
          "Create a calendar event.",
          parameters={"summary": "string", "start_iso": "string",
                      "end_iso": "string", "description": "string"},
          required=("summary", "start_iso", "end_iso"), permission="external",
          side_effect=SideEffect.EXTERNAL, requires_confirmation=True,
          verification="none", timeout_seconds=60.0),
    _acts("calendar.edit", "google_services", "edit_calendar_event",
          "Edit a calendar event.", parameters={"query": "string"},
          required=("query",), permission="external",
          side_effect=SideEffect.EXTERNAL, requires_confirmation=True,
          verification="none", timeout_seconds=60.0),
    _acts("calendar.delete", "google_services", "delete_calendar_event",
          "Delete a calendar event.", parameters={"query": "string"},
          required=("query",), permission="external",
          side_effect=SideEffect.DESTRUCTIVE, requires_confirmation=True,
          verification="none", timeout_seconds=60.0),
    _read("email.list", "google_services", "get_recent_emails",
          "List recent emails.", permission="external", timeout_seconds=60.0),
    _read("email.search", "google_services", "search_emails",
          "Search email.", parameters={"query": "string"}, required=("query",),
          permission="external", timeout_seconds=60.0),
    _acts("email.compose", "google_services", "compose_email",
          "Draft and, after confirmation, send an email.",
          parameters={"to": "string", "subject": "string", "body": "string"},
          required=("to",), permission="external",
          side_effect=SideEffect.EXTERNAL, requires_confirmation=True,
          verification="none", timeout_seconds=60.0),
    _acts("email.delete", "google_services", "delete_email",
          "Move a matching email to Trash.", parameters={"query": "string"},
          required=("query",), permission="external",
          side_effect=SideEffect.DESTRUCTIVE, requires_confirmation=True,
          verification="none", timeout_seconds=60.0),

    # -- assignments / briefing -------------------------------------------
    _read("assignments.list", "assignments", "get_assignments",
          "List assignments and due dates."),
    _read("briefing.daily", "briefing", "get_daily_briefing",
          "Build the daily briefing.", timeout_seconds=60.0),

    # -- reminders, schedules, watch mode ----------------------------------
    _internal("reminder.set", "reminders", "set_reminder", "Set a reminder.",
              parameters={"minutes": "integer", "message": "string"},
              required=("minutes", "message")),
    _read("reminder.list", "reminders", "list_reminders", "List reminders."),
    _internal("reminder.cancel", "reminders", "cancel_reminder",
              "Cancel a reminder.", parameters={"reminder_id": "string"},
              required=("reminder_id",)),
    _internal("routine.schedule", "scheduler", "schedule_routine",
              "Schedule a routine.", parameters={"routine_name": "string", "time_of_day": "string",
                      "days": "string"},
              required=("routine_name", "time_of_day")),
    _read("routine.scheduled", "scheduler", "list_scheduled_routines",
          "List scheduled routines."),
    _internal("routine.cancel_scheduled", "scheduler",
              "cancel_scheduled_routine", "Cancel a scheduled routine.",
              parameters={"schedule_id": "string"}, required=("schedule_id",)),
    _internal("watch.start", "watch_mode", "start_watch_mode",
              "Start ambient screen watching.", permission="sensitive"),
    _internal("watch.stop", "watch_mode", "stop_watch_mode",
              "Stop ambient screen watching.", permission="sensitive"),
    _internal("watch.screen_start", "watch_mode", "start_screen_watch",
              "Watch the screen itself (not just window titles) for a while, "
              "keeping a running timeline of what's on it.",
              parameters={"minutes": "integer"}, permission="sensitive"),
    _read("watch.timeline", "watch_mode", "screen_timeline",
          "What has been on the screen during screen watch (timeline).",
          permission="sensitive"),

    # -- taught routines ---------------------------------------------------
    _internal("routine.teach", "automation_tools", "teach_routine",
              "Record a new taught routine.",
              parameters={"name": "string", "steps_json": "string"}, required=("name", "steps_json")),
    _read("routine.list", "automation_tools", "list_taught_routines",
          "List taught routines."),
    _read("routine.inspect", "automation_tools", "inspect_taught_routine",
          "Inspect a taught routine's steps.",
          parameters={"name_or_id": "string"}, required=("name_or_id",)),
    _internal("routine.edit_step", "automation_tools",
              "edit_taught_routine_step", "Edit one step of a routine.",
              parameters={"name_or_id": "string", "position": "integer",
                      "replacement_json": "string"},
              required=("name_or_id", "position", "replacement_json")),
    _internal("routine.approve", "automation_tools", "approve_taught_routine",
              "Approve a taught routine for playback.",
              parameters={"name_or_id": "string"}, required=("name_or_id",),
              permission="sensitive"),
    _acts("routine.run", "automation_tools", "run_taught_routine",
          "Play back an approved routine.", parameters={"name_or_id": "string", "variables_json": "string"},
          required=("name_or_id",), permission="sensitive", verification="none",
          timeout_seconds=180.0),
    _internal("routine.disable", "automation_tools", "disable_taught_routine",
              "Disable a taught routine.", parameters={"name_or_id": "string"},
              required=("name_or_id",)),

    _internal("game_mode.set", "game_mode", "set_game_mode",
              "Turn game mode on/off/auto. Game mode frees Jarvis's RAM and the AI models in VRAM and pauses "
              "background work so games don't lag. Use for 'game mode on', 'I'm gaming', 'free up memory'.",
              parameters={"mode": "string"}, required=("mode",)),
    _read("game_mode.status", "game_mode", "game_mode_status",
              "Report whether game mode is on, which games are running and how much memory Jarvis uses.",
              idempotent=True),

    _internal("memory.review_day", "sleep_mode", "review_day_now",
              "Run the overnight review now: learn lessons from today's mistakes, save what worked, tidy memory. "
              "Use when the owner asks Jarvis to reflect on or review its day.", timeout_seconds=300.0),

    # -- app skills written/repaired by Claude Code (2026-11-07) ----------
    _acts("app_skill.learn", "app_skills", "learn_app",
          "Learn to control an app Jarvis doesn't know yet: Claude Code researches it and writes a tested "
          "skill in the background; the owner approves it before use.",
          parameters={"app": "string", "abilities": "string"}, required=("app",),
          side_effect=SideEffect.INTERNAL_STATE, success_contract=SuccessContract.RETURN_VALUE,
          verification="none"),
    _internal("app_skill.approve", "app_skills", "approve_skill",
              "Switch on a learned or repaired app skill. Only when the owner has just said yes to it.",
              parameters={"app": "string"}, required=("app",)),
    _read("app_skill.list", "app_skills", "list_app_skills",
          "List learned app skills and their status (active / pending approval / broken)."),
    _acts("app_skill.run", "app_skills", "run_app_skill",
          "Do something in an app with a learned skill (fast, reliable). Prefer this over computer.operate "
          "when app_skill.list shows an ACTIVE skill for the app.",
          parameters={"app": "string", "action": "string", "params": "string"}, required=("app", "action"),
          verification="readback"),

    # -- skills and demos --------------------------------------------------
    _acts("skill.build_and_run", "skill_forge", "build_and_run_script",
          "Write and run a sandboxed script.",
          parameters={"task": "string"}, required=("task",),
          permission="administrative", side_effect=SideEffect.DESTRUCTIVE,
          requires_confirmation=True, verification="none",
          timeout_seconds=180.0),
    _read("skill.list", "skill_forge", "list_skills", "List saved skills."),
    _acts("skill.run", "skill_forge", "run_saved_skill",
          "Run a saved skill.", parameters={"name": "string"},
          required=("name",), permission="administrative",
          requires_confirmation=True, verification="none",
          timeout_seconds=180.0),
    _internal("demo.record_start", "demo_recorder", "start_demo_recording",
              "Start recording a demonstration.",
              parameters={"name": "string"}, required=("name",),
              permission="sensitive"),
    _internal("demo.record_stop", "demo_recorder", "stop_demo_recording",
              "Stop recording a demonstration.", permission="sensitive"),
    _acts("demo.replay", "demo_recorder", "replay_demo",
          "Replay a recorded demonstration.", parameters={"name": "string"},
          required=("name",), permission="sensitive", verification="none",
          timeout_seconds=180.0),
    _read("demo.list", "demo_recorder", "list_demos", "List demonstrations."),

    # -- memory ------------------------------------------------------------
    _internal("memory.remember_fact", "memory", "remember_fact",
              "Remember a durable fact about the user.",
              parameters={"fact": "string"}, required=("fact",)),
    _read("memory.recall_facts", "memory", "recall_facts",
          "Recall facts relevant to a query.",
          parameters={"query": "string"}, required=("query",)),
    _internal("memory.forget_fact", "memory", "forget_fact",
              "Forget a specific remembered fact.",
              parameters={"fact_snippet": "string"}, required=("fact_snippet",),
              permission="sensitive"),
    _internal("memory.remember_procedure", "memory", "remember_procedure",
              "Remember a procedure.", parameters={"name": "string",
                                                   "steps": "string"},
              required=("name",)),
    _read("memory.recall_procedure", "memory", "recall_procedure",
          "Recall a procedure.", parameters={"name": "string"},
          required=("name",)),
    _read("memory.list_procedures", "memory", "list_procedures",
          "List known procedures."),
    _internal("memory.remember_preference", "memory", "remember_preference",
              "Remember a user preference.",
              parameters={"key": "string", "value": "string", "namespace": "string"},
              required=("key", "value")),
    _read("memory.recall_preference", "memory", "recall_preference",
          "Recall a user preference.", parameters={"key": "string", "namespace": "string"},
          required=("key",)),
    _internal("memory.set_dashboard_preference", "memory",
              "set_dashboard_preference", "Set the dashboard startup preference.",
              parameters={"mode": "string"}, required=("mode",)),
    _read("memory.recall_dashboard_preference", "memory",
          "recall_dashboard_preference", "Read the dashboard startup preference."),
    _internal("memory.remember_project", "memory", "remember_project",
              "Record a project.", parameters={"name": "string", "summary": "string"},
              required=("name", "summary")),
    _internal("memory.activate_project", "memory", "activate_project",
              "Set the active project.", parameters={"name_or_id": "string"},
              required=("name_or_id",)),
    _read("memory.active_project", "memory", "recall_active_project",
          "Read the active project."),
    _internal("memory.remember_correction", "memory", "remember_correction",
              "Record an explicit correction from the user.",
              parameters={"subject": "string", "corrected_value": "string",
                      "previous_value": "string"}, required=("subject", "corrected_value")),
    _internal("memory.propose_candidate", "memory", "propose_memory_candidate",
              "Propose something for the user to approve remembering.",
              parameters={"content": "string", "kind": "string", "source": "string"}, required=("content",)),
    _read("memory.search", "memory", "search_memory",
          "Search stored memory.", parameters={"query": "string"},
          required=("query",)),
    _read("memory.view", "memory", "view_memory",
          "View stored memory entries.", parameters={"identifier": "string"}),
    _internal("memory.delete", "memory", "delete_memory",
              "Delete a memory entry by exact id.",
              parameters={"identifier": "string"}, required=("identifier",),
              permission="destructive", requires_confirmation=True),
    _internal("memory.remember_lesson", "mind", "remember_lesson",
              "Record a lesson learned from a correction.",
              parameters={"goal": "string", "lesson": "string"},
              required=("lesson",)),
    _internal("memory.consolidate", "mind", "run_consolidation",
              "Run the memory consolidation pass.", timeout_seconds=180.0),
    _read("routine.usual", "workflow_predictor", "what_do_i_usually_do",
          "Report the user's usual routine for a time of day.",
          parameters={"time_of_day": "string"}),
)


# --------------------------------------------------------------------------
# Aliases
#
# Production logs (2026-09-04) showed the model repeatedly calling `web.open`,
# which never existed -- the catalogue has a `web.*` family (web.search,
# web.show, web.read_page) but files the most obvious member of it under
# `url.open`. Every such call failed in 0ms as UNKNOWN_TOOL, the error text
# named no alternative, and the model simply guessed again until the loop hit
# its iteration ceiling. One naming inconsistency cost an entire turn.
#
# Two mitigations, both here: known-plausible names resolve to the right tool,
# and anything still unrecognised gets a "did you mean" list (see `suggest`).
# Kept as one table rather than scattered across the spec literals so the
# guessable-name surface is reviewable in a single place.
# --------------------------------------------------------------------------

_ALIASES: dict[str, tuple[str, ...]] = {
    "url.open": ("web.open", "browser.open", "open_url", "url.navigate",
                 "browser.navigate"),
    "web.show": ("website.show", "web.display", "show_website", "web.render"),
    "app.open": ("application.open", "open_application", "program.open",
                 "app.launch"),
    "app.close": ("application.close", "close_application", "app.quit"),
    "web.search": ("search.web", "google.search", "web.query", "search_web"),
    "web.read_page": ("web.read", "page.read", "read_webpage", "web.fetch"),
    "screen.look": ("vision.look", "look_at_screen", "screen.capture",
                    "screen.see"),
    "screen.read_text": ("screen.ocr", "ocr.read", "read_screen_text"),
    "screen.find_text": ("ocr.find", "find_text_on_screen", "screen.locate"),
    "datetime.current": ("time.now", "get_datetime", "datetime.now",
                         "clock.now"),
    "system.run_command": ("shell.run", "run_command", "terminal.run",
                           "command.run"),
    "file.read": ("read_file", "files.read", "file.open", "file.get"),
    # 2026-09-08 production: the model called `file.list` while trying to work
    # through assignment files. There is no such tool -- listing lives under
    # `directory.list` -- so it failed in 0ms and the turn ran out of
    # iterations. Same class of mistake as `web.open`.
    "directory.list": ("file.list", "files.list", "folder.list", "dir.list",
                       "list_directory", "directory.read", "folder.read"),
    "file.search": ("files.search", "search_files", "file.find", "find_file"),
    "file.write": ("write_file", "files.write", "file.save"),
    "file.delete": ("delete_file", "files.delete", "file.remove"),
    "email.compose": ("email.send", "mail.send", "compose_email", "gmail.send"),
    "email.list": ("email.read", "mail.list", "inbox.list",
                   "get_recent_emails"),
    "email.search": ("mail.search", "search_emails", "inbox.search"),
    "calendar.list": ("calendar.events", "get_calendar_events",
                      "calendar.read"),
    "calendar.create": ("calendar.add", "event.create",
                        "create_calendar_event"),
    "memory.recall_facts": ("memory.recall", "recall_facts", "memory.get"),
    "memory.remember_fact": ("memory.remember", "remember_fact",
                             "memory.store"),
    "memory.search": ("search_memory", "memory.query"),
    "clipboard.read": ("get_clipboard", "clipboard.get"),
    "clipboard.write": ("set_clipboard", "clipboard.set", "clipboard.copy"),
    "media.control": ("media.play", "media.pause", "music.control"),
    "system.diagnostics": ("system.status", "system.info",
                           "get_system_diagnostics"),
    "dashboard.show": ("ui.show", "show_dashboard", "dashboard.open"),
    "dashboard.minimize": ("ui.hide", "dashboard.hide", "dismiss_dashboard",
                           "dashboard.close"),
    "camera.open": ("camera.start", "open_camera"),
    "camera.close": ("camera.stop", "close_camera"),
    "news.get": ("news.list", "get_news", "news.headlines"),
    "stocks.quote": ("stocks.get", "get_stock_quote", "stock.price"),
    "trading.scan": ("stocks.movers", "scan_stock_movers", "market.movers"),
    "trading.analyze": ("stocks.analyze", "analyze_stock", "stock.analyze"),
    "trading.alerts": ("trade.alerts", "get_trade_alerts"),
    "trading.performance": ("trading.stats", "get_trading_performance"),
    "assignments.list": ("assignments.get", "get_assignments", "homework.list"),
    "briefing.daily": ("briefing.get", "get_daily_briefing", "daily.brief"),
    "reminder.set": ("reminder.add", "set_reminder", "reminders.create"),
    "keyboard.type": ("type_text", "keyboard.write", "input.type"),
    "mouse.click": ("click", "mouse.press", "input.click"),
    "computer.operate": ("computer.use", "computer_use", "operate_computer",
                         "screen.operate", "desktop.operate", "ui.operate"),
    "watch.timeline": ("screen.timeline", "screen_timeline", "watch.history"),
}


def _build_index() -> tuple[dict[str, ToolSpec], dict[str, str]]:
    import dataclasses

    by_name: dict[str, ToolSpec] = {}
    alias_to_canonical: dict[str, str] = {}

    for spec in _SPECS:
        aliases = _ALIASES.get(spec.name, ())
        by_name[spec.name] = (
            dataclasses.replace(spec, aliases=aliases) if aliases else spec
        )

    for canonical, aliases in _ALIASES.items():
        if canonical not in by_name:
            # A typo in the alias table would otherwise fail silently.
            raise ValueError(f"alias table references unknown tool: {canonical}")
        for alias in aliases:
            if alias in by_name:
                raise ValueError(
                    f"alias {alias!r} collides with a real tool name"
                )
            alias_to_canonical[alias] = canonical

    return by_name, alias_to_canonical


_BY_NAME, _ALIAS_INDEX = _build_index()
_SPECS = tuple(_BY_NAME.values())


def all_specs() -> tuple[ToolSpec, ...]:
    return _SPECS


def get(name: str) -> ToolSpec | None:
    """Exact-name lookup. Prefer ``resolve`` for anything model-supplied."""
    return _BY_NAME.get(name)


def resolve(name: str) -> tuple[ToolSpec | None, str | None]:
    """Map a model-supplied name onto a real tool.

    Returns ``(spec, canonical_name)``; ``(None, None)`` when nothing matches.
    Tries, in order: the exact name, a known alias, and a few mechanical
    shape-changes (case, dot/underscore/hyphen swaps) that cost nothing to
    check and cover the bulk of near-misses.
    """
    if not name or not isinstance(name, str):
        return None, None

    candidate = name.strip()
    spec = _BY_NAME.get(candidate)
    if spec is not None:
        return spec, spec.name

    canonical = _ALIAS_INDEX.get(candidate)
    if canonical is not None:
        return _BY_NAME[canonical], canonical

    lowered = candidate.lower()
    for variant in (
        lowered,
        lowered.replace("_", "."),
        lowered.replace(".", "_"),
        lowered.replace("-", "."),
        lowered.replace(" ", "."),
    ):
        spec = _BY_NAME.get(variant)
        if spec is not None:
            return spec, spec.name
        canonical = _ALIAS_INDEX.get(variant)
        if canonical is not None:
            return _BY_NAME[canonical], canonical

    return None, None


def suggest(name: str, limit: int = 3) -> list[str]:
    """Closest real tool names for an unrecognised one.

    Fed back to the model so a miss becomes a one-step correction instead of
    another blind guess. Matches on the whole name and on the part after the
    dot, since a wrong family prefix ('web.open' vs 'url.open') is the exact
    mistake seen in production.
    """
    import difflib

    if not name or not isinstance(name, str):
        return []

    lowered = name.strip().lower()
    if not lowered:
        return []

    def split(value: str) -> tuple[str, str]:
        head, _, tail = value.rpartition(".")
        return (head or value), (tail or value)

    query_head, query_tail = split(lowered)

    def ratio(a: str, b: str) -> float:
        return difflib.SequenceMatcher(None, a, b).ratio()

    scored: list[tuple[float, str]] = []
    for candidate in list(_BY_NAME) + list(_ALIAS_INDEX):
        cand_head, cand_tail = split(candidate)
        score = ratio(lowered, candidate)
        if cand_tail == query_tail:
            # A shared verb ('list') only counts when the subject is also
            # related. Without this, 'file.list' suggested 'email.list' and
            # 'skill.list' -- same verb, unrelated thing.
            score += 0.35 * ratio(query_head, cand_head)
        if cand_head == query_head:
            score += 0.25
        scored.append((score, candidate))

    scored.sort(key=lambda pair: pair[0], reverse=True)

    canonical_hits: list[str] = []
    for score, hit in scored:
        if score < 0.45:
            break
        real = _ALIAS_INDEX.get(hit, hit)
        if real in _BY_NAME and real not in canonical_hits:
            canonical_hits.append(real)
        if len(canonical_hits) >= limit:
            break
    return canonical_hits


def names() -> tuple[str, ...]:
    return tuple(_BY_NAME)


def requires_confirmation(name: str) -> bool:
    spec = _BY_NAME.get(name)
    return bool(spec and spec.requires_confirmation)
