"""
Jarvis's tools. Each function here is exposed to Gemini as something Jarvis can
call on its own. Add a new capability by writing a new function with a clear
docstring and type hints, then adding it to the `tools` list in gemini_client.py.
"""

import os
import subprocess
import datetime
import urllib.parse

import voice
import dashboard_bridge
import mapview


def open_application(app_name: str) -> str:
    """Opens an application, file, or folder on the PC by name or full path,
    in its own normal window. Only call this when you have an actual,
    specific name or path to open -- if the user says something like "open
    that file" or "pull up the app" without a clear target you can identify
    from context, ask which one they mean instead of guessing or calling
    this with a placeholder.

    Args:
        app_name: Name of the application (e.g. "notepad", "calc") or a full
            path to a program, file, or folder to open.
    """
    # 2026-07-15 (user decision): window EMBEDDING is removed -- apps open
    # in their own normal windows, full stop. The dashboard is reserved for
    # JARVIS's own panels (and the user's upcoming agent widgets), not for
    # hosting other programs. Step aside so the opened app is visible over
    # a fullscreen/kiosk dashboard.
    from desktop.runtime import get_desktop_manager

    result = get_desktop_manager().applications.open(app_name)
    if result.status.value == "failed":
        return result.message
    dashboard_bridge.dismiss_dashboard()
    return result.message


def close_application(app_name: str) -> str:
    """Closes an open application window GRACEFULLY by name -- equivalent to
    clicking its X button, so the app can still prompt to save. Always
    prefer this over run_command/taskkill (which force-kills and loses
    unsaved work). Call for "close notepad", "close chrome", "get rid of
    that window".

    Args:
        app_name: The app or part of its window title, e.g. "notepad".
    """
    # 2026-07-17 (live-verified gap): there was no close tool, so the model
    # claimed "Done." without doing anything, then reached for taskkill /F.
    import ctypes
    from desktop.runtime import get_desktop_manager

    needle = app_name.strip().lower()
    if not needle:
        return "Tell me which window to close."
    try:
        windows = get_desktop_manager().windows.list_windows()
    except Exception as e:
        return f"Couldn't enumerate windows: {e}"
    matches = [
        w for w in windows
        if needle in (w.title or "").lower() and (w.title or "").strip() != "Jarvis"
    ]
    if not matches:
        return f"I don't see an open window matching '{app_name}'."
    WM_CLOSE = 0x0010
    target = matches[0]
    try:
        ctypes.windll.user32.PostMessageW(target.handle, WM_CLOSE, 0, 0)
    except Exception as e:
        return f"Couldn't close '{target.title}': {e}"
    remainder = len(matches) - 1
    suffix = f" ({remainder} more window(s) with that name are still open.)" if remainder else ""
    # 2026-10-09 (live log: "app.close state=partial" + the guard correcting
    # the reply): this was verified by "is the PROCESS gone?", but Windows 11
    # Notepad/Chrome keep one process for many windows, so a window that DID
    # close still failed verification. Check the window itself instead.
    import time as _time
    closed = False
    for _ in range(15):
        _time.sleep(0.2)
        try:
            if not ctypes.windll.user32.IsWindow(target.handle):
                closed = True
                break
        except Exception:
            break
    if closed:
        return {"status": "ok", "verified": True, "message": f"Closed '{target.title}'.{suffix}"}
    return {
        "status": "partial",
        "verified": False,
        "message": f"Asked '{target.title}' to close, but it's still open -- it may be asking to save changes.{suffix}",
    }


def open_url(url: str) -> str:
    """Opens a website in the user's real default browser, with Jarvis
    stepping aside so it's visible. Only call this with an actual URL -- if
    what to open is unclear, ask instead of guessing.

    Args:
        url: The URL to open, e.g. "https://youtube.com".
    """
    return show_website(url)


def open_map(location: str) -> str:
    """Shows an interactive (pan/zoom, drop-a-marker) map of a location inside
    the dashboard -- not a separate browser tab (Block 10). Falls back to a
    static map image if the live map can't be geocoded.

    Args:
        location: The place to show on the map, e.g. "London" or
            "1600 Amphitheatre Parkway, Mountain View".
    """
    # Interactive Leaflet map first (geocode -> live pan/zoom map widget).
    try:
        geo = mapview.geocode(location)
    except Exception:
        geo = None
    if geo:
        lat, lon, display_name = geo
        dashboard_bridge.push_live_map(
            lat, lon, 13, [{"lat": lat, "lng": lon, "label": display_name}], display_name
        )
        return f"Here's a live map of {display_name.split(',')[0]}."

    # Fallback: static rendered image (offline geocoder / place not found).
    try:
        image_path, display_name = mapview.render_map(location)
    except Exception as e:
        return f"Couldn't pull up a map for '{location}': {e}"
    dashboard_bridge.show_map(display_name, image_path)
    return f"Here's the map for {display_name}."


def show_dashboard() -> str:
    """Brings the Jarvis dashboard (the HUD screen) to the front of the
    display and keeps it there. Call this whenever the user asks to see,
    open, show, bring up, bring back, or pull up the dashboard/HUD/interface
    -- any phrasing. Never use run_command for this.
    """
    dashboard_bridge.show_dashboard()
    return "The dashboard is up."

def minimize_dashboard() -> str:
    """Minimizes the dashboard to the Windows taskbar while Jarvis keeps
    running and listening. Use for hide, close, dismiss, or minimize requests.
    """
    dashboard_bridge.minimize_dashboard()
    return "Dashboard minimized."

def dismiss_dashboard() -> str:
    """Minimizes the dashboard to the taskbar without stopping Jarvis."""
    dashboard_bridge.dismiss_dashboard()
    return "Dashboard minimized."


def pin_dashboard_to_corner(corner: str = "bottom-right") -> str:
    """Shrinks Jarvis into a small, always-on-top circular widget pinned to
    a corner of the screen -- it stays visible over other windows, animating
    with Jarvis's voice state, without taking up the display. Call this when
    the user asks Jarvis to stay in a corner, be smaller, sit at the side,
    become a widget, or stop taking the whole screen.

    Args:
        corner: One of "top-left", "top-right", "bottom-left",
            "bottom-right". Defaults to "bottom-right".
    """
    if corner not in ("top-left", "top-right", "bottom-left", "bottom-right"):
        corner = "bottom-right"
    dashboard_bridge.pin_to_corner(corner)
    return f"Pinned myself to the {corner.replace('-', ' ')} of your screen."


def unpin_dashboard() -> str:
    """Restores Jarvis from the small pinned corner widget back to the
    full-screen dashboard. Call when the user asks Jarvis to go back to
    full screen, get bigger, or come off the corner.
    """
    dashboard_bridge.unpin()
    return "Back to full screen."


_WIDGET_ALIASES = {
    "info": "info", "note": "info", "notes": "info", "panel": "info",
    "text": "info", "opened": "info", "calendar": "info", "email": "info",
    "mail": "info", "quote": "info", "stock": "info", "headlines": "info",
    "map": "map", "assignments": "assign", "assignment": "assign",
    "assign": "assign", "news": "news", "chart": "chart",
    "commodities": "chart", "feed": "feed", "clock": "clock",
    "web": "web", "website": "web", "site": "web", "page": "web",
    "browser": "web",
    "diagnostics": "diagnostics", "diagnostic": "diagnostics",
    "diagnosis": "diagnostics", "diagn": "diagnostics",
    "system": "diagnostics", "health": "diagnostics",
    "memory": "memory", "memories": "memory", "mem": "memory",
    "plugin": "plugins", "plugins": "plugins", "plug": "plugins",
    "plugins switcher": "plugins", "plugin switcher": "plugins",
    "setting": "settings", "settings": "settings", "preferences": "settings",
}


def close_dashboard_widget(widget: str) -> str:
    """Closes ONE floating widget on the Jarvis dashboard (the rest of the
    dashboard stays). Call this when the user asks to close, remove, or get
    rid of a specific widget/panel/card on the dashboard -- e.g. the note
    about an opened app, the map, the news list, the assignments panel.

    Args:
        widget: Which widget to close. One of: "info" (any text readout --
            opened-app notes, calendar, email, news text, stock quotes),
            "map", "assignments", "news", "chart", "feed", "clock",
            "diagnostics", "memory", "plugins", "settings".
    """
    widget_type = _WIDGET_ALIASES.get(widget.strip().lower())
    if widget_type is None:
        return (
            f"I don't have a widget called '{widget}'. The closable ones are: "
            "info, map, assignments, news, chart, feed, clock, diagnostics, "
            "memory, plugins, settings."
        )
    dashboard_bridge.close_widget(widget_type)
    return f"Closed the {widget.strip().lower()} widget."


def close_all_dashboard_widgets() -> str:
    """Closes every floating widget on the Jarvis dashboard at once (the
    dashboard itself stays). Call when the user asks to clear the dashboard,
    close all the widgets, or clean up the screen -- prefer this over
    dismissing the whole dashboard when they only mention widgets.
    """
    dashboard_bridge.close_all_widgets()
    return "All widgets closed."


def enter_kiosk_mode() -> str:
    """Switches Jarvis into true-kiosk fullscreen: hides the Windows taskbar
    and runs edge-to-edge with nothing of the OS showing. Call when the user
    asks to go full screen, hide the taskbar, enter kiosk mode, or make Jarvis
    take over the whole screen.
    """
    dashboard_bridge.enter_kiosk()
    return "Full kiosk mode. The taskbar's hidden -- say \"show the taskbar\" to bring it back."


def exit_kiosk_mode() -> str:
    """Leaves kiosk fullscreen and brings the Windows taskbar back. Call when
    the user asks to show the taskbar, exit kiosk/fullscreen mode, or get the
    normal desktop shell back. Jarvis keeps running.
    """
    dashboard_bridge.exit_kiosk()
    return "Taskbar's back."


def open_dashboard_widget(widget: str) -> str:
    """Opens one of Jarvis's built-in floating widgets on the dashboard. Call
    when the user asks to show/open/pull up a specific panel like the news,
    the chart, or the clock as a floating card.

    Args:
        widget: One of "news", "chart", "clock", "feed", "assignments",
            "diagnostics", "memory", "plugins", "settings".
    """
    widget_type = _WIDGET_ALIASES.get(widget.strip().lower())
    if widget_type is None or widget_type in ("info", "map"):
        return (
            f"I can't open a '{widget}' widget directly. Openable ones are: "
            "news, chart, clock, feed, assignments, diagnostics, memory, "
            "plugins, settings."
        )
    dashboard_bridge.open_widget(widget_type)
    return f"Opened the {widget.strip().lower()} widget."


def move_dashboard_widget(widget: str, position: str) -> str:
    """Moves a floating dashboard widget to a corner of the screen. Call when
    the user asks to move/snap/put a widget somewhere -- "put the map top
    right", "move the news to the bottom left".

    Args:
        widget: Which widget -- "info", "map", "news", "chart", "feed",
            "clock", "assignments", "web", "diagnostics", "memory",
            "plugins", "settings".
        position: One of "top-left", "top-right", "bottom-left",
            "bottom-right".
    """
    widget_type = _WIDGET_ALIASES.get(widget.strip().lower())
    if widget_type is None:
        return f"I don't have a widget called '{widget}'."
    pos = position.strip().lower().replace(" ", "-")
    if pos not in ("top-left", "top-right", "bottom-left", "bottom-right"):
        return "Tell me a corner: top-left, top-right, bottom-left, or bottom-right."
    dashboard_bridge.open_widget(widget_type)
    dashboard_bridge.snap_widget(widget_type, pos)
    return f"Moved the {widget.strip().lower()} widget to the {pos.replace('-', ' ')}."


def resize_dashboard_widget(widget: str, change: str) -> str:
    """Grows or shrinks a floating dashboard widget. Call when the user asks
    to make a widget bigger/larger or smaller.

    Args:
        widget: Which widget -- "info", "map", "news", "chart", "feed",
            "clock", "assignments", "web", "diagnostics", "memory",
            "plugins", "settings".
        change: "bigger" or "smaller".
    """
    widget_type = _WIDGET_ALIASES.get(widget.strip().lower())
    if widget_type is None:
        return f"I don't have a widget called '{widget}'."
    c = change.strip().lower()
    factor = 1.3 if c in ("bigger", "larger", "grow", "up") else 0.75 if c in ("smaller", "shrink", "down") else None
    if factor is None:
        return "Do you want it bigger or smaller?"
    dashboard_bridge.open_widget(widget_type)
    dashboard_bridge.resize_widget(widget_type, factor)
    return f"Made the {widget.strip().lower()} widget {c}."


# 2026-07-15: the old _BROWSER_ONLY_HOSTS tuple that lived here was dead code
# -- embed policy moved to browser/policy.py (EmbedPolicy), which is what
# show_website's browser-manager call actually consults.


def show_website(url: str, force_browser: bool = True) -> str:
    """Opens a website in the user's real default browser (their logins,
    their tabs), with Jarvis stepping aside so it's visible.

    2026-07-15 (user decision): in-dashboard website EMBEDDING is removed.
    Every site now opens externally; the dashboard is reserved for JARVIS's
    own panels and the user's upcoming agent widgets. The browser/ engine
    and its policy remain for verification and future agent use.

    Args:
        url: The website to show, e.g. "https://en.wikipedia.org/wiki/Iron_Man".
        force_browser: Kept for compatibility; every call opens the real
            browser now regardless of this value.
    """
    original = url.strip()
    if not _re.match(r"^https?://", url, _re.IGNORECASE):
        url = "https://" + url
    else:
        scheme, rest = url.split("://", 1)
        url = scheme.lower() + "://" + rest

    # 2026-07-17 (live-verified): a bare word like "wikipedia" became
    # https://wikipedia -- a dead hostname, so the browser showed nothing.
    # A host with no dot can't resolve; open a search for it instead.
    host = urllib.parse.urlparse(url).netloc
    if "." not in host:
        url = "https://www.google.com/search?q=" + urllib.parse.quote(original)

    from browser.runtime import get_browser_manager

    result = get_browser_manager().navigate(url, preference="external")
    if result.navigation_requested:
        # Step aside so the browser is actually visible over kiosk/fullscreen.
        #
        # 2026-09-08 (log-verified): this call sat outside any try, so when
        # the webview window refused to minimize -- it raised RuntimeError in
        # production on 09-04 -- an otherwise SUCCESSFUL navigation was
        # reported as a failed tool. The page had opened; JARVIS announced a
        # failure. Getting out of the way is cosmetic, and a cosmetic step
        # must never invalidate the action it accompanies.
        try:
            dashboard_bridge.dismiss_dashboard()
        except Exception as exc:
            print(f"[actions] Couldn't step aside after navigating: {exc}")
    return result.message


import re as _re


def _youtube_id(url: str):
    """Pulls the 11-char video id out of any common YouTube URL shape."""
    for pat in (r"[?&]v=([A-Za-z0-9_-]{11})", r"youtu\.be/([A-Za-z0-9_-]{11})",
                r"/embed/([A-Za-z0-9_-]{11})", r"/shorts/([A-Za-z0-9_-]{11})"):
        m = _re.search(pat, url)
        if m:
            return m.group(1)
    return None


def _youtube_search_first_id(query: str):
    """Resolves a plain description to a concrete video id by scraping the
    YouTube results page (keyless). 2026-07-15 bug fix: the old
    `/embed?listType=search` player is unreliable (log-verified 'error 153
    player configuration' on the live run) -- embedding a real /embed/<id>
    URL is what actually works."""
    import urllib.request
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
    except Exception as e:
        print(f"[actions] YouTube search fetch failed ({e}).")
        return None
    m = _re.search(r'"videoId":"([A-Za-z0-9_-]{11})"', html)
    return m.group(1) if m else None


def play_video(query_or_url: str) -> str:
    """Plays a video in the user's real browser -- use for "play X on
    youtube", "put on some lofi", a YouTube link, or any request to watch or
    listen to something. A specific YouTube link plays that video; a plain
    description resolves to the top YouTube match and plays it.

    2026-07-15 (user decision): the in-dashboard embedded player is removed;
    video opens in the default browser like everything else.

    Args:
        query_or_url: A YouTube/video URL, or a description to search for
            (e.g. "lofi hip hop radio" or "Iron Man suit up scene").
    """
    q = query_or_url.strip()
    if q.lower().startswith("http"):
        vid = _youtube_id(q)
        target = f"https://www.youtube.com/watch?v={vid}" if vid else q
    else:
        vid = _youtube_search_first_id(q)
        if vid:
            target = f"https://www.youtube.com/watch?v={vid}"
        else:
            # Couldn't resolve a video -- open the search results instead.
            target = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(q)
    return show_website(target)


def run_command(command: str) -> str:
    """Runs a shell command on the PC and returns its output. Always asks the
    user to say "yes" to confirm before running anything, since commands can
    change or delete files.

    Only include exactly the app(s)/process(es) the user actually named --
    never chain in an extra one (e.g. don't add "/IM chrome.exe" to a
    taskkill just because "close the tabs" sounds browser-related, unless
    they specifically said Chrome/browser). If it's unclear which app they
    mean, ask instead of guessing and hitting more than one process at once.

    Args:
        command: The exact shell command to execute, e.g. "dir" or "ipconfig".
    """
    if not voice.confirm(f"I want to run the command: {command}."):
        return "Command was not confirmed, so I skipped it."
    try:
        result = subprocess.run(
            command, shell=True, capture_output=True, text=True, timeout=30,
            # No console flash under pythonw (2026-07-15); output is captured anyway.
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        output = result.stdout.strip() or result.stderr.strip() or "(no output)"
        return output[:1500]
    except Exception as e:
        return f"Command failed: {e}"


def read_file(path: str) -> str:
    """Reads and returns the text contents of a file.

    Args:
        path: Full path to the file to read.
    """
    from desktop.runtime import get_desktop_manager

    result = get_desktop_manager().files.read_text(path)
    if result.status.value == "success":
        return str(result.data.get("content", ""))[:3000]
    return result.message


def write_file(path: str, content: str) -> str:
    """Writes text content to a file, creating or overwriting it. Always asks
    the user to say "yes" to confirm first.

    Only call this when the user has explicitly asked to save, write, or
    create a file (e.g. "save this to a file", "write that down for me").
    Do NOT use this to answer questions or give explanations/instructions —
    those should just be spoken back as a normal reply instead.

    Args:
        path: Full path to the file to write.
        content: The text content to write into the file.
    """
    if not voice.confirm(f"I want to write to the file at {path}."):
        return "Write was not confirmed, so I skipped it."
    return _write_file_confirmed(path, content)


def _write_file_confirmed(path: str, content: str) -> str:
    """Internal write primitive; callers must enforce exact confirmation."""
    from desktop.runtime import get_desktop_manager

    return get_desktop_manager().files.atomic_write(path, content).message


def delete_file(path: str, permanent: bool = False) -> str:
    """Moves one exact file or folder to the Recycle Bin after confirmation.
    Permanent deletion is restricted to one exact file and uses a separately
    scoped confirmation.

    Args:
        path: Exact target path; wildcards are not accepted.
        permanent: False uses the Recycle Bin; True permanently deletes one file.
    """
    from desktop.runtime import get_desktop_manager
    from security.runtime import confirmation_manager

    try:
        target = str(get_desktop_manager().files.resolve(path))
    except Exception as exc:
        return f"The delete path is invalid: {exc}"
    kind = "permanently delete" if permanent else "move to the Recycle Bin"
    if not voice.confirm(f"I want to {kind} the exact target at {target}."):
        return "Delete was not confirmed, so I skipped it."
    arguments = {"path": target, "permanent": permanent}
    token = confirmation_manager.issue(
        action="file.delete",
        target=target,
        arguments=arguments,
    )
    return get_desktop_manager().files.delete(
        target,
        confirmation_token=token,
        permanent=permanent,
    ).message


def list_directory(path: str = ".") -> str:
    """Lists files and folders inside a directory.

    Args:
        path: Folder path to list. Defaults to the current directory.
    """
    try:
        items = os.listdir(path)
        return ", ".join(items) if items else "(empty folder)"
    except Exception as e:
        return f"Couldn't list {path}: {e}"


def get_datetime() -> str:
    """Returns the current date and time."""
    return datetime.datetime.now().strftime("%A, %B %d %Y, %I:%M %p")


def media_control(action: str) -> str:
    """Controls whatever music/video is playing on the PC (Spotify, YouTube,
    any player) via the system media keys. Call for "pause the music",
    "next song", "turn it up/down", "mute". To play a SPECIFIC new song,
    open it with open_url (e.g. a YouTube/Spotify search URL) instead.

    Args:
        action: One of "play_pause", "next", "previous", "stop",
            "volume_up", "volume_down", "mute".
    """
    from desktop.runtime import get_desktop_manager

    return get_desktop_manager().media.control(action).message


_SKIP_DIRS = {"venv", "node_modules", "__pycache__", ".git", "AppData", "$Recycle.Bin", "Windows", "Program Files", "Program Files (x86)"}


def search_files(name_contains: str, folder: str = "") -> str:
    """Searches the user's files by name and returns matching paths.
    Read-only and safe -- nothing is opened, moved, or changed. Call when
    the user asks to find a file/folder ("find my essay", "where's that
    pdf about X"). Pair with open_application(path) to open a result, or
    read_file(path) to read one.

    Args:
        name_contains: Text the file/folder name should contain (case
            insensitive), e.g. "essay" or ".pdf".
        folder: Folder to search in. Empty searches the user's home
            folder (Desktop, Documents, Downloads, etc.).
    """
    root = folder or os.path.expanduser("~")
    needle = name_contains.strip().lower()
    if not needle:
        return "Give me part of the file name to search for."
    matches = []
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")]
            for name in filenames + dirnames:
                if needle in name.lower():
                    matches.append(os.path.join(dirpath, name))
                    if len(matches) >= 40:
                        break
            if len(matches) >= 40:
                break
    except Exception as e:
        return f"Search failed: {e}"
    if not matches:
        return f"No files matching '{name_contains}' under {root}."
    listing = "\n".join(matches)
    dashboard_bridge.show_text_stage("File Search", f"{len(matches)} HITS", listing)
    return listing
