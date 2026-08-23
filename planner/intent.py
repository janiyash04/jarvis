"""Deterministic routing for dashboard commands that must not depend on AI."""

import re
from enum import Enum


class DashboardIntent(str, Enum):
    SHOW = "show"
    MINIMIZE = "minimize"


_SHOW_PHRASES = (
    "open the dashboard",
    "show the dashboard",
    "open dashboard",
    "show dashboard",
    "bring up the dashboard",
    "bring back the dashboard",
    "pull up the dashboard",
    "show me the dashboard",
    "open up the dashboard",
    "dashboard up",
)

_MINIMIZE_PHRASES = (
    "turn off the dashboard for now",
    "turn off the dashboard",
    "hide the dashboard",
    "close the dashboard",
    "minimize the dashboard",
    "dismiss the dashboard",
    "put away the dashboard",
    "hide dashboard",
    "close dashboard",
    "minimize dashboard",
    "dismiss dashboard",
)


def _normalize(text: str) -> str:
    return re.sub(r"[^\w\s]", "", text).strip().lower()


def detect_dashboard_intent(text: str):
    """Return a dashboard intent only for explicit show/minimize language."""
    normalized = _normalize(text)
    if any(phrase in normalized for phrase in _MINIMIZE_PHRASES):
        return DashboardIntent.MINIMIZE
    if any(phrase in normalized for phrase in _SHOW_PHRASES):
        return DashboardIntent.SHOW
    return None
