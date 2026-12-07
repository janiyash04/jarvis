"""Fast deterministic routing for clear local commands."""

from dataclasses import dataclass, field
from enum import Enum
import re
from urllib.parse import urlparse


class IntentKind(str, Enum):
    STOP = "stop"
    SLEEP = "sleep"
    QUIT = "quit"
    DASHBOARD_SHOW = "dashboard_show"
    DASHBOARD_MINIMIZE = "dashboard_minimize"
    KIOSK_ENTER = "kiosk_enter"
    KIOSK_EXIT = "kiosk_exit"
    CAMERA_OPEN = "camera_open"
    CAMERA_CLOSE = "camera_close"
    GESTURE_START = "gesture_start"
    GESTURE_STOP = "gesture_stop"
    MEDIA = "media"
    DATETIME = "datetime"
    WIDGET_OPEN = "widget_open"
    APP_OPEN = "app_open"
    URL_OPEN = "url_open"


@dataclass(frozen=True)
class RoutedIntent:
    kind: IntentKind
    original_transcript: str
    confidence: float
    arguments: dict[str, str] = field(default_factory=dict)


_EXACT: dict[str, tuple[IntentKind, dict[str, str]]] = {
    "stop": (IntentKind.STOP, {}),
    "cancel": (IntentKind.STOP, {}),
    "cancel everything": (IntentKind.STOP, {}),
    "emergency stop": (IntentKind.STOP, {}),
    "be quiet": (IntentKind.STOP, {}),
    "go to sleep": (IntentKind.SLEEP, {}),
    "go back to sleep": (IntentKind.SLEEP, {}),
    "stop listening": (IntentKind.SLEEP, {}),
    "quit": (IntentKind.QUIT, {}),
    "exit": (IntentKind.QUIT, {}),
    "quit jarvis": (IntentKind.QUIT, {}),
    "show the dashboard": (IntentKind.DASHBOARD_SHOW, {}),
    "open the dashboard": (IntentKind.DASHBOARD_SHOW, {}),
    "bring up the dashboard": (IntentKind.DASHBOARD_SHOW, {}),
    "minimize the dashboard": (IntentKind.DASHBOARD_MINIMIZE, {}),
    "hide the dashboard": (IntentKind.DASHBOARD_MINIMIZE, {}),
    "close the dashboard": (IntentKind.DASHBOARD_MINIMIZE, {}),
    "turn off the dashboard for now": (IntentKind.DASHBOARD_MINIMIZE, {}),
    "enter kiosk mode": (IntentKind.KIOSK_ENTER, {}),
    "go fullscreen": (IntentKind.KIOSK_ENTER, {}),
    "hide the taskbar": (IntentKind.KIOSK_ENTER, {}),
    "exit kiosk mode": (IntentKind.KIOSK_EXIT, {}),
    "leave fullscreen": (IntentKind.KIOSK_EXIT, {}),
    "show the taskbar": (IntentKind.KIOSK_EXIT, {}),
    "open the camera": (IntentKind.CAMERA_OPEN, {}),
    "show the camera": (IntentKind.CAMERA_OPEN, {}),
    "turn on the camera": (IntentKind.CAMERA_OPEN, {}),
    # 2026-07-15 (live-verified): the article-less phrasings fell through to
    # APP_OPEN, so "open camera" tried to launch an app called 'camera'.
    "open camera": (IntentKind.CAMERA_OPEN, {}),
    "show camera": (IntentKind.CAMERA_OPEN, {}),
    "turn on camera": (IntentKind.CAMERA_OPEN, {}),
    "open my camera": (IntentKind.CAMERA_OPEN, {}),
    "close the camera": (IntentKind.CAMERA_CLOSE, {}),
    "stop the camera": (IntentKind.CAMERA_CLOSE, {}),
    "turn off the camera": (IntentKind.CAMERA_CLOSE, {}),
    "close camera": (IntentKind.CAMERA_CLOSE, {}),
    "stop camera": (IntentKind.CAMERA_CLOSE, {}),
    "turn off camera": (IntentKind.CAMERA_CLOSE, {}),
    "start gesture control": (IntentKind.GESTURE_START, {}),
    "start hand control": (IntentKind.GESTURE_START, {}),
    "stop gesture control": (IntentKind.GESTURE_STOP, {}),
    "stop hand control": (IntentKind.GESTURE_STOP, {}),
    "play pause": (IntentKind.MEDIA, {"action": "play_pause"}),
    "pause": (IntentKind.MEDIA, {"action": "play_pause"}),
    "resume": (IntentKind.MEDIA, {"action": "play_pause"}),
    "next track": (IntentKind.MEDIA, {"action": "next"}),
    "next song": (IntentKind.MEDIA, {"action": "next"}),
    "previous track": (IntentKind.MEDIA, {"action": "previous"}),
    "previous song": (IntentKind.MEDIA, {"action": "previous"}),
    "mute": (IntentKind.MEDIA, {"action": "mute"}),
    "volume up": (IntentKind.MEDIA, {"action": "volume_up"}),
    "turn it up": (IntentKind.MEDIA, {"action": "volume_up"}),
    "volume down": (IntentKind.MEDIA, {"action": "volume_down"}),
    "turn it down": (IntentKind.MEDIA, {"action": "volume_down"}),
    "what time is it": (IntentKind.DATETIME, {}),
    "whats the time": (IntentKind.DATETIME, {}),
    "what is the date": (IntentKind.DATETIME, {}),
    "whats todays date": (IntentKind.DATETIME, {}),
}


_WIDGET_ALIASES = {
    "news": "news",
    "headlines": "news",
    "chart": "chart",
    "commodities": "chart",
    "clock": "clock",
    "feed": "feed",
    "assignment": "assignments",
    "assignments": "assignments",
    "assign": "assignments",
    "diagnostic": "diagnostics",
    "diagnostics": "diagnostics",
    "diagnosis": "diagnostics",
    "diagn": "diagnostics",
    "health": "diagnostics",
    "memory": "memory",
    "memories": "memory",
    "mem": "memory",
    "plugin": "plugins",
    "plugins": "plugins",
    "plug": "plugins",
    "setting": "settings",
    "settings": "settings",
    "preferences": "settings",
}


def _dashboard_widget(value: str) -> str | None:
    """Resolve a widget phrase while tolerating articles and wake-word noise."""
    words = value.split()
    while words and words[0] in {"me", "the"}:
        words.pop(0)
    while words and words[-1] in {"please", "jarvis", "jar"}:
        words.pop()
    while words and words[-1] in {"widget", "panel", "card", "switcher", "module", "view"}:
        words.pop()
    while words and words[-1] in {"please", "jarvis", "jar"}:
        words.pop()
    return _WIDGET_ALIASES.get(" ".join(words))


def _normalize(text: str) -> str:
    return re.sub(r"[^\w\s.:/\\-]", "", text).strip().lower()


def _looks_compound(text: str) -> bool:
    return bool(re.search(r"\b(?:and then|then|and)\b", text))


def _normalize_url(value: str) -> str | None:
    candidate = value.strip()
    if not re.match(r"^[a-z][a-z0-9+.-]*://", candidate, re.I):
        candidate = "https://" + candidate
    parsed = urlparse(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    if "." not in parsed.netloc and parsed.netloc != "localhost":
        return None
    return candidate


def route_intent(
    transcript: str,
    *,
    previous: RoutedIntent | None = None,
    confidence_threshold: float = 0.9,
) -> RoutedIntent | None:
    original = transcript
    normalized = _normalize(transcript)
    if not normalized or _looks_compound(normalized):
        return None

    exact = _EXACT.get(normalized)
    if exact is not None:
        kind, arguments = exact
        return RoutedIntent(kind, original, 1.0, dict(arguments))

    if previous is not None and normalized in {"no minimize it", "no hide it"}:
        return RoutedIntent(IntentKind.DASHBOARD_MINIMIZE, original, 0.95)

    widget_match = re.fullmatch(r"(?:open|show|display|bring up|pull up)\s+(.+)", normalized)
    if widget_match:
        widget = _dashboard_widget(widget_match.group(1))
        if widget is not None:
            return RoutedIntent(IntentKind.WIDGET_OPEN, original, 0.99, {"widget": widget})

    url_match = re.fullmatch(r"(?:open|go to|visit)\s+(.+)", normalized)
    if url_match:
        target = url_match.group(1).strip()
        # "open x.com on chrome" -- the browser named is where, not part of the address
        target = re.sub(r"\s+(?:on|in|with|using)\s+(?:the\s+)?(?:google\s+)?(?:chrome|edge|firefox|brave|browser|web)$",
                        "", target)
        url = _normalize_url(target)
        if url is not None:
            intent = RoutedIntent(IntentKind.URL_OPEN, original, 0.98, {"url": url})
            return intent if intent.confidence >= confidence_threshold else None

    app_match = re.fullmatch(r"(?:open|launch|start)\s+(.+)", normalized)
    if app_match:
        app_name = app_match.group(1).strip()
        # 2026-11-14 (live log): "open something so that the pc doesnt sleep"
        # went straight to app.open. A description of a goal isn't an app
        # name -- let the brain pick the right tool.
        words = app_name.split()
        descriptive = {"so", "that", "which", "something", "anything", "thing", "things", "doesnt", "doesn't",
                       "dont", "don't", "can", "could", "help", "helps", "way", "keep", "keeps", "stop", "stops",
                       "make", "makes", "for", "to", "if", "when", "because", "what", "how"}
        if len(words) <= 4 and not (set(words) & descriptive) and \
                app_name not in {"it", "that", "something", "an app", "the", "a", "an", "my"}:
            intent = RoutedIntent(
                IntentKind.APP_OPEN,
                original,
                0.94,
                {"app_name": app_name},
            )
            return intent if intent.confidence >= confidence_threshold else None
    return None
