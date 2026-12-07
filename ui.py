"""
Jarvis Shell UI -- 2026-07-10 rewrite: pywebview rendering the real frontend
design from "# JARVIS Project Analysis/Jarvis_ui/JARVIS Shell.dc.html",
ported to a dependency-free shell.html living next to this file.

WHY pywebview (unchanged rationale from the first webview pass): Tkinter has
no compositor, no blur, no animation engine. pywebview embeds the WebView2
engine already built into Windows 10/11 inside a native window -- no browser
chrome, just local HTML/CSS/JS. The entire Python backend (voice.py,
gemini_client.py, actions.py, win32_embed.py, mapview.py, news.py,
stocks.py, main.py's loop) is untouched by this rewrite.

WHAT CHANGED vs the previous inline-HTML draft of this file:
- The UI is now the actual Shell design (ambient clock / core ring /
  dashboard modes, floating draggable widgets, dock, typed command input)
  instead of the interim single-stage HUD.
- HTML lives in shell.html (a real file, editable/previewable in a browser
  on its own) instead of a Python f-string.
- Two-way bridge: Python drives the page via window.jarvis.* calls, and the
  page's typed "ask jarvis..." input calls back into Python via
  window.pywebview.api.on_command(text) -- wire a handler with
  set_command_handler() (main.py does this at startup).
- JS calls made before the page finishes loading are now queued behind a
  loaded event instead of failing silently.

This class keeps the same public surface main.py/dashboard_bridge.py use:
show, hide, set_state, set_conversation, set_assignments, set_panel,
set_info_stage, set_map_stage, embed_app, auto_hide_after, cancel_auto_hide,
run, show_idle_stage, quit -- plus set_command_handler() and push_reply().
"""

import atexit
import base64
import ctypes
import json
import threading
from pathlib import Path

import webview

import win32_embed
import ui_companion
from core import InvalidStateTransition, StateManager, UIMode, VoiceState
from embed_manager import EmbedManager
from performance.decorators import tracked
from performance.models import MetricName
from ui_system import PanelDataProvider, WidgetManager
from ui_system.runtime import get_monitor_provider, get_ui_settings_store

WINDOW_TITLE = "Jarvis"
SHELL_HTML = Path(__file__).parent / "shell.html"


class _JsApi:
    """Exposed to the page as window.pywebview.api. Typed commands from the
    shell's input box land here; each one runs on its own daemon thread so
    the webview's bridge thread is never blocked by a Gemini call or TTS."""

    def __init__(self):
        self._handler = None
        self._embed_mgr = None
        self._browser_handler = None
        self._widget_handler = None
        self._kiosk_handler = None

    def set_handler(self, fn) -> None:
        self._handler = fn

    def set_embed_manager(self, mgr) -> None:
        self._embed_mgr = mgr

    def set_browser_handler(self, handler) -> None:
        self._browser_handler = handler

    def set_widget_handler(self, handler) -> None:
        self._widget_handler = handler

    def set_kiosk_handler(self, handler) -> None:
        self._kiosk_handler = handler

    def on_command(self, text):
        handler = self._handler
        if handler is None or not str(text).strip():
            return None
        threading.Thread(target=handler, args=(str(text).strip(),), daemon=True).start()
        return None

    # ── multi-window embed callbacks (from shell.html app-widgets) ──
    def on_embed_geometry(self, embed_id, x, y, w, h):
        if self._embed_mgr is not None:
            self._embed_mgr.set_geometry(str(embed_id), x, y, w, h)
        return None

    def on_embed_focus(self, embed_id):
        if self._embed_mgr is not None:
            self._embed_mgr.raise_embed(str(embed_id))
        return None

    def on_embed_close(self, embed_id):
        if self._embed_mgr is not None:
            self._embed_mgr.close_embed(str(embed_id))
        return None

    def on_browser_event(self, url, status):
        handler = self._browser_handler
        if handler is not None:
            handler(str(url or ""), str(status or "unknown"))
        return None

    def on_widget_event(self, widget_type, status, geometry=None):
        handler = self._widget_handler
        if handler is not None:
            handler(str(widget_type or ""), str(status or "unknown"), geometry)
        return None

    def on_exit_kiosk(self):
        if self._kiosk_handler is not None:
            threading.Thread(target=self._kiosk_handler, daemon=True).start()
        return None

    def set_ui_handler(self, handler) -> None:
        self._ui_handler = handler

    def on_ui(self, action, value=None):
        """Companion UI events: open_panel, collapse, open_dashboard, pin,
        hover, typing, talk, open_url."""
        handler = getattr(self, "_ui_handler", None)
        if handler is not None:
            threading.Thread(target=handler, args=(str(action or ""), value), daemon=True).start()
        return None


class JarvisUI:
    def __init__(self, state_manager: StateManager | None = None):
        self._state_manager = state_manager
        self._settings_store = get_ui_settings_store()
        self._ui_settings = self._settings_store.load()
        self._monitor_provider = get_monitor_provider()
        self.screen_x, self.screen_y = 0, 0
        # GetSystemMetrics gives virtualized (DPI-unaware) pixel dimensions --
        # this process is never marked DPI-aware, so these numbers stay
        # consistent with both WebView2's CSS pixel space and win32 window
        # coordinates for the embed container below.
        self.screen_w = ctypes.windll.user32.GetSystemMetrics(0)
        self.screen_h = ctypes.windll.user32.GetSystemMetrics(1)

        # 2026-07-11 (user: "i wanted a dashboard ON TOP, not to hide the
        # taskbar"): size Jarvis to the WORK AREA -- the screen minus the
        # taskbar -- so the Windows taskbar stays visible and usable. Jarvis is
        # a full-desktop dashboard that other windows/apps open on top of, NOT
        # a taskbar-hiding kiosk. True kiosk (taskbar hidden) is now an explicit
        # opt-in tool only, never the startup default.
        self.work_x, self.work_y = 0, 0
        self.work_w, self.work_h = self.screen_w, self.screen_h
        try:
            import ctypes.wintypes as _wt
            _rect = _wt.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(_rect), 0):  # SPI_GETWORKAREA
                self.work_x, self.work_y = _rect.left, _rect.top
                self.work_w = _rect.right - _rect.left
                self.work_h = _rect.bottom - _rect.top
        except Exception as e:
            print(f"[ui] Couldn't read the work area ({e}) -- using the full screen.")

        # Prefer the configured monitor, including negative coordinates used
        # by displays positioned to the left/above the primary display. A
        # disconnected saved monitor deterministically falls back to primary.
        try:
            self._monitor = self._monitor_provider.select(self._ui_settings.dashboard_monitor)
            self.screen_x, self.screen_y, self.screen_w, self.screen_h = self._monitor.bounds
            self.work_x, self.work_y, self.work_w, self.work_h = self._monitor.work_area
        except Exception as e:
            self._monitor = None
            print(f"[ui] Couldn't enumerate displays ({e}) -- using the primary work area.")

        margin = 60
        self._embed_x = margin
        self._embed_y = 96
        self._embed_w = self.work_w - 2 * margin
        self._embed_h = self.work_h - 96 - 120  # leaves room for the dock

        # 2026-11-07 companion UI: Jarvis starts as a small orb in the corner
        # (not a full-screen window). It grows into a caption pill while you
        # talk, a chat panel when clicked, and the full dashboard on request.
        self._work = (self.work_x, self.work_y, self.work_w, self.work_h)
        self._cprefs = ui_companion.load_prefs()
        saved = self._cprefs.get("orb_xy")
        self._orb_xy = ui_companion.clamp_orb(saved, self._work) if saved else ui_companion.default_orb_xy(self._work)
        self._layout = "orb"
        self._panel_pinned = bool(self._cprefs.get("panel_pinned", False))
        self._hovering = False
        self._typing = False
        self._collapse_timer = None
        self._dnd_hidden = False
        self._full_by_user = False
        self._layout_lock = threading.RLock()
        self._talk_handler = None
        ox, oy, ow, oh = ui_companion.geometry("orb", self._orb_xy, self._work)

        self._api = _JsApi()
        self._window = webview.create_window(
            WINDOW_TITLE,
            url=str(SHELL_HTML),
            js_api=self._api,
            width=ow, height=oh, x=ox, y=oy,
            frameless=True, easy_drag=False, on_top=True,
            hidden=False, minimized=False, background_color="#0b0f17",
            min_size=(48, 48),  # pywebview's default (200, 100) made the orb window too big
        )

        self._ready = threading.Event()
        self._window.events.loaded += self._handle_loaded
        # 2026-11-14 (live log): after WebView2 died, every background JS call
        # dumped an ObjectDisposedException traceback. Once closed, stop calling.
        self._closed = False
        try:
            self._window.events.closed += lambda *a: setattr(self, "_closed", True)
        except Exception:
            pass

        self._hwnd = None
        self._stage_mode = "idle"          # 'idle' | 'embed'
        self._last_you = None              # dedupes the double set_conversation() call per turn
        self._embedded_hwnd = None
        self._embed_container_hwnd = None
        self._hide_timer = None
        self._pinned = False               # pinned-to-corner mini-widget mode
        self._kiosk = False                # true-fullscreen, taskbar-hidden mode
        self._user_minimized = False       # 2026-11-07: startup is the corner orb, not a minimized window
        self._browser_lock = threading.RLock()
        self._browser_state = {"url": "", "title": "", "status": "closed"}
        self._api.set_browser_handler(self._on_browser_event)
        self._api.set_widget_handler(self._on_widget_event)
        self._api.set_kiosk_handler(self.exit_kiosk)
        self._api.set_ui_handler(self._on_ui)
        self._widgets = WidgetManager()
        self._panels = PanelDataProvider(
            state_manager=self._state_manager,
            settings_store=self._settings_store,
        )
        # Guarantee the taskbar comes back no matter how the process ends
        # (normal quit, unhandled exception that reaches exit). A hidden
        # taskbar with no restore path is exactly the kind of thing that
        # strands a user, so this safety net is registered once, up front.
        atexit.register(win32_embed.show_taskbar)

        # Multi-window embedding (desktop-shell part 2): each opened app/folder
        # becomes its own movable widget. The manager reparents native windows
        # into per-widget containers and keeps them glued to the HTML frames.
        self._embeds = EmbedManager(self._get_hwnd, self._call_js)
        self._api.set_embed_manager(self._embeds)

    # ---- internal helpers ----

    def _handle_loaded(self):
        self._ready.set()
        self._get_hwnd()  # warm the cache once the window actually exists
        try:  # 2026-11-07: orb icon + "Jarvis" on the taskbar, pin relaunches Jarvis
            import app_identity
            app_identity.brand_window(self._hwnd)
        except Exception as exc:
            print(f"[app] branding failed: {exc}")
        self.apply_ui_settings(self._ui_settings)
        self.set_suspended(True)
        self._call_js("jarvis.setCompanionPinned", self._panel_pinned)
        self._call_js("jarvis.setSounds", bool(self._cprefs.get("sounds", True)))
        try:
            import re as _re
            about = (Path(__file__).with_name("profile") / "about_me.md").read_text(encoding="utf-8")
            match = _re.search(r"[Mm]y name is (\w+)", about)
            if match:
                self._call_js("jarvis.setUserName", match.group(1))
        except Exception:
            pass
        self.set_layout("orb")
        threading.Thread(target=self._watch_fullscreen, name="ui-dnd", daemon=True).start()

    # ── companion layouts (2026-11-07) ────────────────────────────────────
    # orb   -> idle: a small orb in the corner, always available, never in the way
    # pill  -> during a voice turn: orb + live caption, never takes focus
    # panel -> clicked, or Jarvis has a card to show: chat, cards, typing
    # full  -> the big dashboard: on request, or for maps / web / camera

    @property
    def layout(self) -> str:
        return self._layout

    def set_tray(self, tray) -> None:
        self._tray = tray

    def talk(self) -> None:
        """Start a voice turn (tray menu / taskbar)."""
        if self._talk_handler:
            self._talk_handler()

    def set_talk_handler(self, fn) -> None:
        self._talk_handler = fn

    def _remember_orb_position(self) -> None:
        """The orb can be dragged; keep wherever the user put it."""
        if self._layout != "orb":
            return
        rect = ui_companion.window_rect(self._get_hwnd())
        if rect and getattr(self, "_orb_placed", False):
            xy = ui_companion.clamp_orb((rect[0], rect[1]), self._work, rect[2] - rect[0])
            if xy != tuple(self._orb_xy):
                self._orb_xy = xy
                self._cprefs["orb_xy"] = list(xy)
                ui_companion.save_prefs(self._cprefs)

    def set_layout(self, layout: str, *, activate: bool = False) -> None:
        if layout not in ("orb", "pill", "panel", "full") or getattr(self, "_closed", False):
            return
        with self._layout_lock:
            self._ready.wait(timeout=15)
            self._remember_orb_position()
            self._cancel_collapse()
            previous, self._layout = self._layout, layout
            hwnd = self._get_hwnd()
            scale = ui_companion.dpi_scale(hwnd)
            self._work = ui_companion.work_area_for(hwnd, self._work)  # physical pixels
            if not self._cprefs.get("orb_xy") and previous == "orb" and not getattr(self, "_orb_placed", False):
                self._orb_xy = ui_companion.default_orb_xy(self._work, scale)
            self._orb_placed = True
            x, y, w, h = ui_companion.geometry(layout, self._orb_xy, self._work, scale)
            if layout != "full":
                self._pinned = False
                self._kiosk = False
            self._call_js("jarvis.setLayout", layout)
            if hwnd:
                ui_companion.make_tiny_capable(hwnd)
                ui_companion.shape(hwnd, layout, w, h)
                if not (self._dnd_hidden and layout in ("orb", "pill")):
                    try:  # pywebview's own resize/move run on the window's thread
                        self._window.resize(max(1, round(w / scale)), max(1, round(h / scale)))
                        self._window.move(round(x / scale), round(y / scale))
                    except Exception as e:
                        print(f"[ui] pywebview resize failed: {e}")
                    ui_companion.place(hwnd, x, y, w, h, topmost=True, activate=activate)
                    # pywebview's resize lands asynchronously on the UI thread and
                    # can drop the window region -- re-apply the shape after it.
                    threading.Timer(0.35, ui_companion.shape, args=(hwnd, layout, w, h)).start()
                    got = ui_companion.window_rect(hwnd)
                    if got and (got[2] - got[0], got[3] - got[1]) != (w, h):
                        print(f"[ui] {layout}: asked {w}x{h} at {x},{y}, got {got} (scale {scale})")
            else:
                try:
                    self._window.resize(w, h)
                    self._window.move(x, y)
                except Exception as e:
                    print(f"[ui] Couldn't resize for the {layout} layout: {e}")
            self.set_suspended(layout != "full")
            if layout == "panel":
                self._call_js("jarvis.focusInput") if activate else None
                self._schedule_collapse(45)
            mode = {"orb": UIMode.ORB, "pill": UIMode.ORB, "panel": UIMode.ORB, "full": UIMode.FULL_DASHBOARD}[layout]
            if previous != layout:
                self._record_ui_mode(mode, f"companion_{layout}")

    def _cancel_collapse(self) -> None:
        if self._collapse_timer:
            self._collapse_timer.cancel()
            self._collapse_timer = None

    def _schedule_collapse(self, seconds: float) -> None:
        """Back to the orb after `seconds` -- unless the panel is pinned, the
        mouse is over it, the user is typing, or an app/widget is open."""
        self._cancel_collapse()

        def collapse():
            self._collapse_timer = None
            if self._layout == "panel" and (self._panel_pinned or self._hovering or self._typing):
                self._schedule_collapse(20)
                return
            if self._layout == "full" and (self._full_by_user or self._stage_mode == "embed"):
                return
            if self._state_manager is not None:
                try:
                    if self._state_manager.snapshot().voice_state in (VoiceState.SPEAKING, VoiceState.THINKING):
                        self._schedule_collapse(5)
                        return
                except Exception:
                    pass
            self.set_layout("orb")

        self._collapse_timer = threading.Timer(seconds, collapse)
        self._collapse_timer.daemon = True
        self._collapse_timer.start()

    def _on_ui(self, action: str, value) -> None:
        truthy = str(value).lower() in ("true", "1", "yes")
        if action == "open_panel":
            self.set_layout("panel", activate=True)
        elif action == "collapse":
            self._full_by_user = False
            self.set_layout("orb")
        elif action == "open_dashboard":
            self._full_by_user = True
            self.show_dashboard_view()
        elif action == "pin":
            self._panel_pinned = truthy
            self._cprefs["panel_pinned"] = truthy
            ui_companion.save_prefs(self._cprefs)
        elif action == "hover":
            self._hovering = truthy
        elif action == "typing":
            self._typing = truthy
        elif action == "talk":
            handler = self._talk_handler
            if handler is not None:
                handler()
        elif action == "debug":
            print(f"[ui] companion: {value}")
        elif action == "open_url" and str(value).startswith(("http://", "https://")):
            import webbrowser
            webbrowser.open(str(value))

    def _watch_fullscreen(self) -> None:
        """Do-not-disturb: hide the orb/pill while a game, full-screen video
        or presentation is in front; bring it back afterwards."""
        import time as _time
        while True:
            _time.sleep(1.5)
            try:
                hwnd = self._get_hwnd()
                busy = ui_companion.foreground_is_fullscreen(hwnd)
                if busy and not self._dnd_hidden and self._layout in ("orb", "pill"):
                    self._dnd_hidden = True
                    ui_companion.hide(hwnd)
                    print(f"[ui] do-not-disturb on (full-screen: {getattr(ui_companion.foreground_is_fullscreen, 'last', '?')})")
                elif not busy and self._dnd_hidden:
                    self._dnd_hidden = False
                    if self._layout in ("orb", "pill"):
                        self.set_layout(self._layout)
            except Exception:
                pass

    def _on_browser_event(self, url: str, status: str) -> None:
        with self._browser_lock:
            if not url or url == self._browser_state["url"]:
                self._browser_state["status"] = status

    def _on_widget_event(self, widget_type: str, status: str, geometry=None) -> None:
        """Mirror JS widget lifecycle without trusting arbitrary page data."""
        if not widget_type:
            return
        try:
            if status in {"open", "update"}:
                bounds = None
                if isinstance(geometry, dict):
                    values = tuple(int(geometry.get(key, 0)) for key in ("x", "y", "w", "h"))
                    if values[2] > 0 and values[3] > 0:
                        bounds = values
                self._widgets.opened(widget_type, bounds)
            elif status == "closed":
                self._widgets.closed(widget_type)
            elif status == "failed":
                self._widgets.failed(widget_type, "frontend reported failure")
        except (KeyError, TypeError, ValueError) as exc:
            print(f"[ui] Ignored invalid widget event for {widget_type!r}: {exc}")

    def _get_hwnd(self):
        if self._hwnd is None:
            self._hwnd = win32_embed.find_window_by_title(WINDOW_TITLE, timeout=8.0)
        return self._hwnd

    def _call_js(self, func_name: str, *args) -> None:
        """Runs jarvis.<func>(...) in the page. Safe from any thread; waits
        for the page's loaded event first so early calls (e.g. the startup
        greeting racing the WebView2 load) are delayed instead of lost."""
        if not self._ready.wait(timeout=45):  # 2026-12-03: slow startups dropped the first news push
            print(f"[ui] Page never finished loading -- dropped JS call {func_name}.")
            return
        if getattr(self, "_closed", False):
            return
        call = func_name + "(" + ", ".join(json.dumps(a) for a in args) + ")"
        try:
            self._window.evaluate_js(call)
        except Exception as e:
            print(f"[ui] JS call failed ({func_name}): {e}")

    def _record_ui_mode(self, mode: UIMode, reason: str) -> None:
        if self._state_manager is None:
            return
        try:
            self._state_manager.set_ui_mode(mode, reason=reason)
        except InvalidStateTransition as exc:
            print(f"[ui] State transition rejected after native UI action: {exc}")

    # ---- typed-command bridge ----

    def set_command_handler(self, fn) -> None:
        """fn(text) is called (on a background thread) whenever the user
        types a command into the shell's input box and presses Enter."""
        self._api.set_handler(fn)

    def push_reply(self, text: str) -> None:
        """Appends an assistant message to the conversation log WITHOUT
        echoing a user line first -- used for typed commands, where the page
        already echoed the user's input itself."""
        self._call_js("jarvis.say", text)

    # ---- public API (same surface as before) ----

    @tracked(MetricName.UI, operation="dashboard_restore")
    def show(self):
        self._user_minimized = False  # an explicit show cancels a "get out of the way"
        if self._layout != "full":
            self.set_layout("full", activate=True)
        # 2026-07-15 bug fix: show() while pinned as the corner orb used to
        # record FULL_DASHBOARD in the state manager while the window was
        # still orb-sized (64px). Restore the real full-screen geometry first.
        if self._pinned:
            self._pinned = False
            self._ready.wait(timeout=15)
            try:
                self._window.resize(self.work_w, self.work_h)
                self._window.move(self.work_x, self.work_y)
            except Exception as e:
                print(f"[ui] Couldn't restore the full-screen window from the orb: {e}")
            self._call_js("jarvis.setLayout", "full")
        restored = False
        try:
            self._window.show()
            self._window.restore()  # in case it was minimized by minimize_dashboard
            restored = True
        except Exception as e:
            print(f"[ui] Couldn't show the dashboard: {e}")
        if self._kiosk:
            win32_embed.hide_taskbar()  # re-enter kiosk when brought back
        win32_embed.set_topmost(self._get_hwnd(), True)
        self._call_js("jarvis.wake")  # ambient clock -> core ring, if needed
        if restored:
            self.set_suspended(False)
        self._cancel_hide()
        if restored:
            mode = UIMode.KIOSK if self._kiosk else UIMode.FULL_DASHBOARD
            self._record_ui_mode(mode, "dashboard_shown")

    def show_dashboard_view(self):
        """Bring the shell forward and select its information-dense dashboard mode."""
        self.show()
        self._stage_mode = "dashboard"
        self._call_js("jarvis.setMode", "dash")

    @tracked(MetricName.UI, operation="orb_open")
    def pin_to_corner(self, corner: str | None = None, size: int | None = None):
        """2026-07-10 (asked for out loud during testing: "can you stay at
        the corner of the screen"): shrinks Jarvis into a small always-on-top
        ring widget parked in a screen corner -- like a video-call presence
        badge. Voice states still animate the ring. unpin() restores the
        full-screen shell."""
        if self._kiosk:
            self._kiosk = False
            win32_embed.show_taskbar()
            self._call_js("jarvis.setKiosk", False)
        # 2026-11-07: the corner orb IS the companion orb now.
        self._release_embedded_if_any()
        self.set_layout("orb")
        return
        self._pinned = True
        self._user_minimized = False
        self._cancel_hide()
        self._release_embedded_if_any()
        self._ready.wait(timeout=15)
        corner = corner or self._ui_settings.orb_corner
        size = size or self._ui_settings.orb_size
        monitor = self._monitor
        if monitor is None:
            x = self.work_x + 16 if "left" in corner else self.work_x + self.work_w - size - 16
            y = self.work_y + 16 if "top" in corner else self.work_y + self.work_h - size - 16
        else:
            x, y = monitor.place_orb(corner, size)
        try:
            self._window.resize(size, size)
            self._window.move(x, y)
        except Exception as e:
            print(f"[ui] Couldn't move the window to the corner: {e}")
        self._call_js("jarvis.setLayout", "mini")
        self.set_suspended(False)
        shown = False
        try:
            self._window.show()
            shown = True
        except Exception as e:
            print(f"[ui] Couldn't show the pinned widget: {e}")
        win32_embed.set_topmost(self._get_hwnd(), True)
        if shown:
            self._record_ui_mode(UIMode.ORB, "orb_shown")

    @tracked(MetricName.UI, operation="orb_close")
    def unpin(self):
        """Restores the full-screen shell from pinned-corner mode.
        2026-07-15: show() now owns the orb->full geometry restore."""
        self.show()

    def enter_kiosk(self):
        """True-kiosk fullscreen: hides the Windows taskbar and forces Jarvis
        edge-to-edge on top, so nothing of the OS shows (2026-07-11 -- "make
        it completely full screen no taskbar"). Everything the user opens
        comes up ON TOP of Jarvis as a widget/embed, so they never need the
        desktop underneath. Reversible via exit_kiosk(), the tray Quit, a
        voice command, and the atexit safety net."""
        self._kiosk = True
        self._pinned = False
        self._user_minimized = False
        self._stage_mode = "dashboard"
        self._ready.wait(timeout=15)
        self._call_js("jarvis.setLayout", "full")
        try:
            self._window.show()
            self._window.restore()
            self._window.resize(self.screen_w, self.screen_h)
            self._window.move(self.screen_x, self.screen_y)
        except Exception as e:
            print(f"[ui] Couldn't force fullscreen for kiosk mode: {e}")
        # Deliberately does NOT force topmost here -- z-order is owned by
        # show()/to_background() (Jarvis is the backdrop shell; opened apps and
        # widgets render on top of it). Kiosk only owns geometry + the taskbar.
        win32_embed.set_topmost(self._get_hwnd(), True)
        self._call_js("jarvis.setMode", "dash")
        self._call_js("jarvis.setKiosk", True)
        self.set_suspended(False)
        self._cancel_hide()
        win32_embed.hide_taskbar()
        self._record_ui_mode(UIMode.KIOSK, "kiosk_entered")

    def exit_kiosk(self):
        """Leaves kiosk mode: brings the Windows taskbar back. Jarvis stays
        running (full-screen), just no longer hiding the OS shell."""
        self._kiosk = False
        win32_embed.show_taskbar()
        self._ready.wait(timeout=15)
        try:
            self._window.resize(self.work_w, self.work_h)
            self._window.move(self.work_x, self.work_y)
        except Exception as e:
            print(f"[ui] Couldn't restore the work-area window after kiosk mode: {e}")
        self._call_js("jarvis.setKiosk", False)
        self.set_suspended(False)
        self._record_ui_mode(UIMode.FULL_DASHBOARD, "kiosk_exited")

    @tracked(MetricName.UI, operation="dashboard_minimize")
    def minimize_dashboard(self):
        """2026-11-07: "get out of the way" collapses to the corner orb."""
        self._kiosk = False
        win32_embed.show_taskbar()
        self._call_js("jarvis.setKiosk", False)
        self._full_by_user = False
        self.set_layout("orb")
        return
        self._user_minimized = True
        self._kiosk = False
        self._cancel_hide()
        win32_embed.show_taskbar()
        self._call_js("jarvis.setKiosk", False)
        self._ready.wait(timeout=15)
        minimized = False
        try:
            self._window.minimize()
            minimized = True
        except Exception as e:
            print(f"[ui] Couldn't minimize through pywebview ({e}); trying Win32.")
            hwnd = self._get_hwnd()
            if hwnd:
                try:
                    ctypes.windll.user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
                    minimized = True
                except Exception as e2:
                    print(f"[ui] Couldn't minimize the dashboard through Win32: {e2}")
        if minimized:
            self.set_suspended(True)
            self._record_ui_mode(UIMode.MINIMIZED, "dashboard_minimized")

    def is_minimized(self) -> bool:
        """Out of the way: minimized, or just the corner orb / voice pill.
        2026-11-18: 'close the dashboard' collapsed to the orb but this still
        said 'shown', so every attempt reported 'couldn't confirm'."""
        return self._user_minimized or self._layout in ("orb", "pill")

    def capture_ui_state(self) -> str:
        """Snapshot the logical layout before vision temporarily excludes it."""
        if self._state_manager is not None:
            return self._state_manager.snapshot().ui_mode.value
        if self._user_minimized:
            return UIMode.MINIMIZED.value
        if self._pinned:
            return UIMode.ORB.value
        if self._kiosk:
            return UIMode.KIOSK.value
        return UIMode.FULL_DASHBOARD.value

    def exclude_for_capture(self) -> bool:
        """Hide the window while computer-use takes a screenshot.
        2026-11-18 (live log): after screen control ran from Telegram, the full
        dashboard popped up over ChatGPT. Restores weren't paired with hides:
        a second restore fell through to show(), i.e. the full dashboard.
        Now only a hide this method did is undone, back to the exact layout."""
        if getattr(self, "_capture_hidden", False):
            return True
        if self.capture_ui_state() in {UIMode.MINIMIZED.value, UIMode.HIDDEN.value} and self._layout != "full":
            return True
        previous = self._layout
        ok = bool(self.hide())
        if ok:
            self._capture_hidden = True
            self._layout_before_hide = previous
            self._kiosk_before_hide = self._kiosk
        return ok

    def restore_after_capture(self, mode: str) -> None:
        """Undo exclude_for_capture's hide -- and nothing else."""
        if not getattr(self, "_capture_hidden", False):
            return
        self._capture_hidden = False
        previous = getattr(self, "_layout_before_hide", None) or "orb"
        self._layout_before_hide = None
        self.set_suspended(False)
        self.set_layout(previous)
        if previous == "full" and getattr(self, "_kiosk_before_hide", False) and not self._kiosk:
            self.enter_kiosk()

    def to_background(self):
        """2026-07-10 'default screen' change: instead of hiding when idle,
        Jarvis stays visible but drops to the BOTTOM of the window stack --
        desktop-wallpaper style. Your other windows cover it while you work;
        an empty desktop shows Jarvis. show() brings it back to the front."""
        # 2026-11-07: "idle" now means the corner orb. A pinned chat panel
        # stays; an embedded app keeps the dashboard.
        if self._layout == "panel" and self._panel_pinned:
            return
        if self._kiosk:
            self.exit_kiosk()
        if self._stage_mode != "embed":
            self._full_by_user = False
            self._release_embedded_if_any()
            self.set_layout("orb")
            return
        if self._user_minimized:
            return
        self._release_embedded_if_any()
        self._cancel_hide()
        # Wait for the page so the very first call at startup (racing
        # webview.start) doesn't try to reposition a window that isn't
        # created yet.
        self._ready.wait(timeout=15)
        try:
            self._window.show()
        except Exception as e:
            print(f"[ui] Couldn't show the dashboard: {e}")
        hwnd = self._get_hwnd()
        if hwnd:
            win32_embed.set_topmost(hwnd, False)
            try:
                HWND_BOTTOM = 1
                SWP_NOMOVE, SWP_NOSIZE, SWP_NOACTIVATE = 0x2, 0x1, 0x10
                ctypes.windll.user32.SetWindowPos(
                    hwnd, HWND_BOTTOM, 0, 0, 0, 0,
                    SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
                )
            except Exception as e:
                print(f"[ui] Couldn't send the dashboard to the background: {e}")
        # 2026-07-15 smart modes: sinking to the backdrop is "sleep" -- show
        # the ambient clock face rather than a frozen core/dash view.
        self._call_js("jarvis.setMode", "ambient")

    @tracked(MetricName.UI, operation="dashboard_hide")
    def hide(self) -> bool:
        if self._kiosk:
            self._kiosk = False
            win32_embed.show_taskbar()
            self._call_js("jarvis.setKiosk", False)
        self._release_embedded_if_any()
        win32_embed.set_topmost(self._get_hwnd(), True)  # reset for next time we're shown
        hidden = False
        try:
            self._window.hide()
            hidden = True
        except Exception as e:
            print(f"[ui] Couldn't hide the dashboard: {e}")
        if hidden:
            self.set_suspended(True)
            self._record_ui_mode(UIMode.HIDDEN, "dashboard_hidden")
        return hidden

    def set_state(self, state: str, status_text: str = ""):
        self._call_js("jarvis.setState", state)
        try:  # 2026-11-07: taskbar + tray orb follow the state
            import app_identity
            app_identity.show_state(self._get_hwnd(), state.lower(), getattr(self, "_tray", None))
        except Exception:
            pass
        if self._layout == "orb" and state.lower() in ("listening", "thinking", "speaking"):
            self.set_layout("pill")
        elif state.lower() in ("thinking", "speaking"):
            self._cancel_collapse()
        if self._state_manager is not None:
            voice_states = {
                "listening": VoiceState.LISTENING,
                "thinking": VoiceState.THINKING,
                "speaking": VoiceState.SPEAKING,
                "error": VoiceState.ERROR,
            }
            voice_state = voice_states.get(state.lower())
            if voice_state is not None:
                self._state_manager.set_voice_state(voice_state, reason="ui_voice_animation")

    def set_conversation(self, you_said: str, reply: str):
        # main.py calls this twice per turn: (command, "") when thinking
        # starts, then (command, reply) when it finishes. Push the user line
        # once, the reply when it exists.
        if you_said and you_said != self._last_you:
            self._call_js("jarvis.user", you_said)
            self._last_you = you_said
        if reply:
            self._call_js("jarvis.say", reply)
            self._last_you = None
        if not you_said and not reply:
            self._last_you = None  # old "clear" call -- log itself persists

    # ── smart mode switching -- 2026-07-15 ("switch modes accordingly...
    # without me specifying"). The shell's three modes map to attention:
    # ambient (asleep/idle wallpaper clock), core (listening ring), dash
    # (interactive content). Python flips them from behavior: to_background
    # -> ambient; wake -> core (wake_shell); any USER-DRIVEN visual content
    # -> dash + surface the window. Background feeds (news/chart/ticker)
    # deliberately never flip modes, and an explicit minimize is always
    # respected.

    def wake_shell(self):
        """Ambient clock -> core ring when a session starts, without forcing
        a minimized window back up."""
        if self._layout == "orb":
            self.set_layout("pill")
        elif self._layout == "full":
            self._call_js("jarvis.wake")

    def _smart_dash(self):
        """User-driven visual content: switch to dashboard mode and surface."""
        # 2026-11-07: maps, websites, camera and widgets need room -> the full
        # dashboard (text cards go to the chat panel instead: set_info_stage).
        self._stage_mode = "dashboard"
        self.show()
        self._call_js("jarvis.setMode", "dash")

    def set_assignments(self, text: str):
        self._call_js("jarvis.setAssignments", text)

    def set_news(self, items: list):
        """Populates the dashboard's WORLD // NEWS list. `items` is a list of
        {'title': ..., 'meta': ...} dicts (2026-07-11 feeds fix -- the list
        used to only ever show its placeholder)."""
        self._call_js("jarvis.setNews", items)

    def set_chart(self, series: list, label: str = "", delta: str = "", up: bool = True):
        """Feeds the dashboard chart real data: `series` is a list of numbers,
        drawn as the line; `label`/`delta` label it (2026-07-11 feeds fix --
        the chart used to be hard-coded demo data)."""
        self._call_js("jarvis.setChart", series, label, delta, up)

    def set_panel(self, title: str, text: str):
        """Kept for backward compatibility (google_services.py calendar/Gmail
        results)."""
        self.set_info_stage(title, "LIVE", text)

    def set_info_stage(self, title: str, tag: str, text: str):
        if self._layout == "full":
            self._call_js("jarvis.setInfo", title, tag, text)
            return
        # Text results (research, email, calendar...) become a card in the
        # chat panel -- shown without taking focus.
        self._call_js("jarvis.setInfo", title, tag, text)
        if self._layout != "panel":
            self.set_layout("panel")

    def set_map_stage(self, title: str, image_path: str):
        self._smart_dash()
        try:
            with open(image_path, "rb") as f:
                data_url = "data:image/png;base64," + base64.b64encode(f.read()).decode("ascii")
        except Exception as e:
            title = f"{title} (couldn't load image: {e})"
            data_url = ""
        self._call_js("jarvis.setMap", title, data_url)

    @tracked(MetricName.UI, operation="widget_open")
    def open_widget(self, widget_type: str):
        """Opens a built-in floating widget by type (2026-07-11 voice control)."""
        self._smart_dash()
        try:
            self._widgets.opening(widget_type, monitor_id=getattr(self._monitor, "monitor_id", None))
            if widget_type in self._panels.SUPPORTED:
                self._call_js("jarvis.setPanelData", widget_type, self._panels.data_for(widget_type))
        except KeyError:
            print(f"[ui] Refused unknown widget type: {widget_type!r}")
            return
        except Exception as exc:
            self._widgets.failed(widget_type, str(exc))
            self._call_js("jarvis.setPanelData", widget_type, {"error": str(exc)})
        self._call_js("jarvis.openWidget", widget_type)

    def snap_widget(self, widget_type: str, corner: str):
        """Snaps a widget to a screen corner (2026-07-11 voice control)."""
        self._call_js("jarvis.snapWidget", widget_type, corner)

    def resize_widget(self, widget_type: str, factor: float):
        """Grows/shrinks a widget by a factor (2026-07-11 voice control)."""
        self._call_js("jarvis.resizeWidget", widget_type, factor)

    def show_website(self, url: str, title: str = ""):
        """Renders a website inside the dashboard as an iframe widget
        (2026-07-11 -- websites on top of Jarvis)."""
        with self._browser_lock:
            self._browser_state = {"url": url, "title": title, "status": "requested"}
        self._smart_dash()
        self._call_js("jarvis.showWebsite", url, title)

    def get_website_state(self) -> dict[str, str]:
        with self._browser_lock:
            return dict(self._browser_state)

    def set_live_map(self, lat: float, lng: float, zoom: int, markers: list, title: str = ""):
        """Shows an interactive (pan/zoom) Leaflet map inside the dashboard
        centered on lat/lng with optional markers (Block 10)."""
        self._smart_dash()
        self._call_js("jarvis.setLiveMap", lat, lng, zoom, markers, title)

    def open_camera_widget(self):
        """Opens the live camera tile on the dashboard (Block 12)."""
        self._smart_dash()
        self._call_js("jarvis.openCamera")

    def close_camera_widget(self):
        """Closes the live camera tile."""
        self._call_js("jarvis.closeCamera")

    def set_camera_frame(self, data_url: str):
        """Pushes one webcam frame (a JPEG data URL) into the camera tile."""
        self._call_js("jarvis.setCameraFrame", data_url)

    def show_click_target(self, x: int, y: int, w: int = 46, h: int = 46):
        """Flashes a highlight box at (x, y) just before an automated click
        (audit #3 -- so the user sees where JARVIS is about to act)."""
        self._call_js("jarvis.showClickTarget", x, y, w, h)

    def close_widget(self, widget_type: str):
        if widget_type == "web":
            with self._browser_lock:
                self._browser_state["status"] = "closed"
        self._call_js("jarvis.closeWidget", widget_type)

    def close_all_widgets(self):
        self._embeds.release_all()  # hand embedded apps back as normal windows
        with self._browser_lock:
            self._browser_state["status"] = "closed"
        self._call_js("jarvis.closeAllWidgets")

    def apply_ui_settings(self, settings=None):
        """Apply safe visual preferences immediately to the loaded shell."""
        self._ui_settings = settings or self._settings_store.load()
        self._call_js("jarvis.setReducedMotion", self._ui_settings.reduced_motion)
        self._call_js("jarvis.setAnimationIntensity", self._ui_settings.animation_intensity)

    def set_suspended(self, suspended: bool) -> None:
        """Pause/resume recurring browser work while hidden or minimized."""
        self._call_js("jarvis.setSuspended", bool(suspended))

    def embed_app(self, app_name: str, pid: int):
        # 2026-07-11 part 2: multi-window manager -- each app becomes its own
        # movable widget instead of one shared fixed frame. Runs on its own
        # thread (reparenting can take a couple seconds or fall back).
        threading.Thread(target=self._embeds.start_embed, args=(app_name, pid), daemon=True).start()

    def show_idle_stage(self):
        """Backs out of whatever was showing: releases every embedded app
        (each pops back out as a normal window) and returns to the core ring."""
        self._release_embedded_if_any()
        self._embeds.release_all()
        self._stage_mode = "idle"
        self._call_js("jarvis.hideEmbed")
        self._call_js("jarvis.setMode", "core")

    def auto_hide_after(self, seconds: float):
        """Kept the old name main.py calls, but the behavior is now 'return
        to the background' (still visible, under other windows) rather than
        vanishing entirely -- Jarvis is the default screen, not a popup."""
        self._cancel_hide()
        if self._stage_mode == "embed":
            return  # never auto-hide out from under a live embedded app
        # 2026-11-07 companion: the caption pill folds back into the orb a
        # few seconds after a turn; the panel/dashboard after a longer idle.
        if self._layout == "pill":
            self._schedule_collapse(seconds + 3)
            return
        if self._layout == "panel":
            self._schedule_collapse(45)
            return
        if self._layout == "full" and not self._full_by_user:
            self._schedule_collapse(max(seconds, 30))
            return
        if self._layout in ("orb", "full"):
            return
        self._hide_timer = threading.Timer(seconds, self._background_and_clear)
        self._hide_timer.daemon = True
        self._hide_timer.start()

    def cancel_auto_hide(self):
        self._cancel_hide()

    def quit(self):
        # CRITICAL: unparent every embedded app first. They are child windows
        # of this window -- destroying it with them still parented would close
        # the user's open apps along with Jarvis.
        try:
            self._embeds.release_all()
        except Exception as e:
            print(f"[ui] Couldn't release embedded apps on quit: {e}")
        win32_embed.show_taskbar()  # never leave the taskbar hidden after Jarvis exits
        try:
            self._window.destroy()
        except Exception as e:
            print(f"[ui] Couldn't close the dashboard window cleanly: {e}")

    def run(self):
        """Blocks running the UI. Must be called from the main thread."""
        # 2026-07-15 bug fix (live-verified: YouTube embed "error 153" /
        # "didn't play anything"): shell.html was loaded from a file://
        # origin, which sends NO Referer header -- YouTube's embedded player
        # rejects those requests outright, so every in-dashboard video
        # errored regardless of the video chosen. pywebview's built-in
        # localhost HTTP server gives the page a real http origin, so embeds
        # carry a referrer and play. Falls back to file:// on an older
        # pywebview that lacks the option.
        try:
            webview.start(gui="edgechromium", debug=False, http_server=True)
        except TypeError:
            print("[ui] This pywebview version has no http_server option -- embedded video may refuse to play.")
            webview.start(gui="edgechromium", debug=False)

    # ---- internal ----

    def _cancel_hide(self):
        if self._hide_timer:
            self._hide_timer.cancel()
            self._hide_timer = None

    def _background_and_clear(self):
        self.to_background()
        self._last_you = None
        self._hide_timer = None

    def _release_embedded_if_any(self):
        if self._embedded_hwnd is not None:
            win32_embed.release(self._embedded_hwnd)
            self._embedded_hwnd = None
        if self._embed_container_hwnd is not None:
            win32_embed.destroy_container(self._embed_container_hwnd)
            self._embed_container_hwnd = None
        if self._stage_mode == "embed":
            self._stage_mode = "idle"
            self._call_js("jarvis.hideEmbed")

    # 2026-07-15: removed the dead _embed_app_worker (the pre-part-2
    # single-embed path). embed_app() has delegated to EmbedManager since
    # 2026-07-11; the legacy _embedded_hwnd/_embed_container_hwnd fields stay
    # because _release_embedded_if_any still guards them defensively.
