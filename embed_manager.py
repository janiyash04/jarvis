"""
Multi-window embed manager -- 2026-07-11 (desktop-shell part 2: "pulls up
every folder every app ... on top of itself like a widget").

Part 1's embedding could host ONE native window in a single fixed frame. This
turns that into MANY: each launched app/folder becomes its own movable,
resizable widget, its real Win32 window reparented into a per-widget container
that is kept glued to the HTML widget as the user drags/resizes it.

HOW IT FITS TOGETHER (the important mental model):
- The HTML widget (shell.html openAppWidget) is just the FRAME -- title bar,
  border, drag/resize handles, close button -- drawn by the WebView. Its body
  is an empty transparent placeholder.
- The real app window is a separate Win32 child window reparented (SetParent)
  into a container that sits ON TOP of that body rectangle. Native windows
  always render above WebView content, so the app shows through the body while
  the web-drawn frame shows around it. This is the same overlay trick part 1
  used for its single frame, generalised to N.
- The web frame and the native container live in two different worlds, so they
  are kept in sync by a callback: whenever the widget moves/resizes, shell.html
  reports the body's new pixel rectangle (window.pywebview.api.on_embed_geometry)
  and this manager repositions the container to match.

COORDINATES: shell.html reports the body rect from getBoundingClientRect() (CSS
pixels, viewport origin). The container is a WS_CHILD of Jarvis's own window, so
its coordinates are that window's client pixels. Jarvis runs DPI-unaware (see
ui.py), so CSS px == client px == the same space -- the reported rect is used
directly. On a scaled/high-DPI setup this assumption is the first thing to check
if containers land in the wrong place.

SAFETY: every embedded window is a CHILD of Jarvis's window. If Jarvis exits
without unparenting them, Windows destroys the children too -- i.e. it would
close the user's apps. release_all() MUST therefore be called before the Jarvis
window is destroyed (ui.quit does this), and is also used when the user clears
the screen. Every win32 call here is wrapped so a dead handle (app already
closed by the user) degrades to a no-op rather than raising.

HONESTY NOTE: like all of win32_embed, this is a reparenting hack against other
processes' windows and has NOT been run on real hardware here (no display).
Classic win32 and many Electron apps embed cleanly; modern packaged/UWP apps,
elevated processes, and browsers may refuse -- in which case start_embed falls
back to leaving the app in its own normal window, which is the expected,
non-buggy outcome.
"""

import threading

import win32_embed


class EmbedManager:
    def __init__(self, get_parent_hwnd, call_js):
        # get_parent_hwnd(): -> Jarvis's own window HWND (or None if not ready)
        # call_js(func_name, *args): runs jarvis.<func>(...) in the page
        self._get_parent_hwnd = get_parent_hwnd
        self._call_js = call_js
        self._lock = threading.Lock()
        self._embeds = {}       # id -> {"name", "hwnd", "container"}
        self._geo = {}          # id -> (x, y, w, h) latest reported body rect
        self._geo_events = {}   # id -> threading.Event (first geometry arrived)
        self._counter = 0

    # ── ids / initial placement ──────────────────────────────────────────

    def _new_id(self, name: str) -> str:
        with self._lock:
            self._counter += 1
            n = self._counter
        safe = "".join(c for c in name if c.isalnum()) or "app"
        return f"app-{safe}-{n}"

    def _initial_rect(self):
        """A cascaded starting rectangle so several opened apps don't stack
        exactly on top of each other. Pure UI nicety; the user moves them
        after."""
        with self._lock:
            i = self._counter
        step = 34
        x = 90 + (i % 6) * step
        y = 110 + (i % 6) * step
        return x, y, 820, 560

    # ── lifecycle ────────────────────────────────────────────────────────

    def start_embed(self, app_name: str, pid: int) -> None:
        """Runs on a background thread. Creates the HTML app-widget, waits for
        it to report its real body rectangle, then builds the container there
        and reparents the app's window into it. Falls back to a normal window
        on any failure."""
        if not win32_embed.is_available():
            self._call_js("jarvis.setInfo", "Opened", "NOTE",
                          f"{app_name} opened in its own window.")
            return

        eid = self._new_id(app_name)
        ev = threading.Event()
        with self._lock:
            self._embeds[eid] = {"name": app_name, "hwnd": None, "container": None}
            self._geo_events[eid] = ev

        x, y, w, h = self._initial_rect()
        # Create the frame in the page; it will call back with its body rect.
        self._call_js("jarvis.openAppWidget", eid, app_name, x, y, w, h)

        # Wait briefly for the real body geometry; fall back to an estimated
        # inset (title bar + padding) if the callback doesn't arrive.
        ev.wait(timeout=3.0)
        with self._lock:
            geo = self._geo.get(eid)
            still_open = eid in self._embeds
        if not still_open:
            return  # user closed the widget while we were setting it up
        if geo is None:
            geo = (x + 10, y + 40, w - 20, h - 52)

        parent = self._get_parent_hwnd()
        if not parent:
            self._fail(eid, app_name)
            return

        container = win32_embed.create_container(parent, *geo)
        hwnd = win32_embed.embed_pid_into(pid, container) if container else None

        if not hwnd:
            if container:
                win32_embed.destroy_container(container)
            self._fail(eid, app_name)
            return

        # Success -- but the user may have closed the widget during embedding.
        with self._lock:
            if eid not in self._embeds:
                still_open = False
            else:
                self._embeds[eid]["hwnd"] = hwnd
                self._embeds[eid]["container"] = container
                still_open = True
        if not still_open:
            win32_embed.release(hwnd)
            win32_embed.destroy_container(container)
            return

        self._call_js("jarvis.appWidgetLive", eid)

    def _fail(self, eid: str, app_name: str) -> None:
        with self._lock:
            self._embeds.pop(eid, None)
            self._geo.pop(eid, None)
            self._geo_events.pop(eid, None)
        self._call_js("jarvis.closeAppWidget", eid)
        self._call_js("jarvis.setInfo", "Opened", "NOTE",
                      f"{app_name} opened in its own window (it couldn't be embedded).")

    # ── callbacks from the page (run on the pywebview bridge thread) ──────

    def set_geometry(self, eid: str, x, y, w, h) -> None:
        """The widget moved/resized -- store the new body rect and glue the
        container to it. Also releases the first-geometry event start_embed
        waits on."""
        try:
            rect = (int(x), int(y), int(w), int(h))
        except (TypeError, ValueError):
            return
        with self._lock:
            self._geo[eid] = rect
            ev = self._geo_events.get(eid)
            emb = self._embeds.get(eid)
            container = emb["container"] if emb else None
            hwnd = emb["hwnd"] if emb else None
        if ev is not None and not ev.is_set():
            ev.set()
        if container:
            win32_embed.move_container(container, *rect)
            if hwnd:
                win32_embed.resize_embedded(hwnd, container)

    def raise_embed(self, eid: str) -> None:
        with self._lock:
            emb = self._embeds.get(eid)
            container = emb["container"] if emb else None
        if container:
            win32_embed.raise_container(container)

    def close_embed(self, eid: str) -> None:
        """User closed the widget -- hand the app back as a normal window."""
        with self._lock:
            emb = self._embeds.pop(eid, None)
            self._geo.pop(eid, None)
            self._geo_events.pop(eid, None)
        if not emb:
            return
        if emb.get("hwnd"):
            win32_embed.release(emb["hwnd"])
        if emb.get("container"):
            win32_embed.destroy_container(emb["container"])

    def release_all(self) -> None:
        """Unparents every embedded app back to a normal desktop window and
        destroys the containers. MUST run before Jarvis's window is destroyed
        so the user's apps aren't killed along with it. Also used when the
        user clears the screen."""
        with self._lock:
            embeds = list(self._embeds.values())
            ids = list(self._embeds.keys())
            self._embeds.clear()
            self._geo.clear()
            self._geo_events.clear()
        for emb in embeds:
            if emb.get("hwnd"):
                win32_embed.release(emb["hwnd"])
            if emb.get("container"):
                win32_embed.destroy_container(emb["container"])
        for eid in ids:
            try:
                self._call_js("jarvis.closeAppWidget", eid)
            except Exception:
                pass

    def has_embeds(self) -> bool:
        with self._lock:
            return bool(self._embeds)
