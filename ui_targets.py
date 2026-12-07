"""Numbered on-screen targets for computer use (2026-10-12).

Guessing click coordinates from a screenshot is the weakest way to drive a
PC. Windows already knows where every button, field, link and menu item is
(UI Automation -- the accessibility API screen readers use). This module
lists the interactive elements of the foreground window (plus the taskbar),
draws a numbered box on each one in the screenshot ("set-of-marks"), and lets
the model say "click mark 14" instead of guessing x/y. Clicks then land on
the element's exact center.

Everything degrades gracefully: no UIA, a slow app, or a canvas-drawn UI
(games, some web canvases) just means no marks for that step and the model
falls back to coordinates.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass

# UIA property ids
_NAME, _CONTROL_TYPE, _RECT, _ENABLED, _OFFSCREEN = 30005, 30003, 30001, 30010, 30022
_FOCUSABLE, _LOCALIZED_TYPE, _HAS_FOCUS = 30009, 30004, 30008
TREE_SCOPE_DESCENDANTS = 4

# Control types worth clicking or typing into.
ROLES = {
    50000: "button", 50002: "checkbox", 50003: "combobox", 50004: "edit", 50005: "link",
    50007: "listitem", 50011: "menuitem", 50013: "radio", 50015: "slider", 50016: "spinner",
    50019: "tab", 50024: "treeitem", 50029: "dataitem", 50031: "splitbutton", 50034: "header",
    50035: "headeritem", 50030: "document",
}
MAX_TARGETS = 120
TIME_BUDGET = 2.5  # seconds; slower apps just get no marks this step


@dataclass
class Target:
    mark: int
    role: str
    name: str
    left: int
    top: int
    right: int
    bottom: int
    focused: bool = False

    @property
    def center(self) -> tuple[int, int]:
        return (self.left + self.right) // 2, (self.top + self.bottom) // 2

    def label(self) -> str:
        name = (self.name or "").replace("\n", " ").strip()
        name = name[:60] + ("..." if len(name) > 60 else "")
        focus = " (focused)" if self.focused else ""
        return f"[{self.mark}] {self.role} \"{name}\"{focus}" if name else f"[{self.mark}] {self.role}{focus}"


# -- raw collection (Windows only) -------------------------------------------

def _automation():
    """A fresh IUIAutomation for the calling thread. Each collect() runs on
    its own short-lived worker thread, and COM objects must not cross
    apartments, so nothing is cached between threads."""
    import comtypes
    import comtypes.client

    try:
        comtypes.CoInitializeEx(0x0)  # COINIT_MULTITHREADED, as UIA clients should
    except OSError:
        pass
    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient as UIA
    return comtypes.client.CreateObject(UIA.CUIAutomation, interface=UIA.IUIAutomation), UIA


def _raw_elements(hwnds) -> list[tuple]:
    """(role, name, rect, focused) for interactive, on-screen, enabled elements."""
    uia, UIA = _automation()
    request = uia.CreateCacheRequest()
    for prop in (_NAME, _CONTROL_TYPE, _RECT, _ENABLED, _HAS_FOCUS):
        request.AddProperty(prop)
    condition = uia.CreatePropertyCondition(_OFFSCREEN, False)
    out = []
    for hwnd in hwnds:
        if not hwnd:
            continue
        try:
            root = uia.ElementFromHandle(hwnd)
            found = root.FindAllBuildCache(TREE_SCOPE_DESCENDANTS, condition, request)
        except Exception:
            continue
        for i in range(found.Length):
            el = found.GetElement(i)
            try:
                role = ROLES.get(int(el.CachedControlType))
                if role is None or not el.CachedIsEnabled:
                    continue
                r = el.CachedBoundingRectangle
                out.append((role, str(el.CachedName or ""), (int(r.left), int(r.top), int(r.right), int(r.bottom)),
                            bool(el.CachedHasKeyboardFocus)))
            except Exception:
                continue
            if len(out) > MAX_TARGETS * 4:
                break
    return out


def _foreground_and_taskbar() -> list[int]:
    import ctypes
    user32 = ctypes.windll.user32
    return [int(user32.GetForegroundWindow() or 0), int(user32.FindWindowW("Shell_TrayWnd", None) or 0)]


def _uia_space() -> tuple[int, int]:
    """Screen size in THIS process's coordinate space -- the space UIA rects use."""
    import ctypes
    user32 = ctypes.windll.user32
    return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))


# -- filtering (pure, testable) ------------------------------------------------

def build_targets(raw, space: tuple[int, int], limit: int = MAX_TARGETS) -> list[Target]:
    width, height = space
    seen = set()
    items = []
    for role, name, (l, t, r, b), focused in raw:
        l, t, r, b = max(l, 0), max(t, 0), min(r, width), min(b, height)
        if r - l < 4 or b - t < 4:
            continue
        if (r - l) * (b - t) > 0.6 * width * height and role != "edit":
            continue  # huge panes/documents aren't useful click targets
        key = (l // 3, t // 3, r // 3, b // 3)
        if key in seen:
            continue
        seen.add(key)
        items.append((role, name, l, t, r, b, focused))
    # Named elements first when we must cut, then reading order.
    if len(items) > limit:
        items.sort(key=lambda it: (0 if (it[1] or it[0] == "edit") else 1))
        items = items[:limit]
    items.sort(key=lambda it: (it[3] // 12, it[2]))
    return [Target(i + 1, role, name, l, t, r, b, focused)
            for i, (role, name, l, t, r, b, focused) in enumerate(items)]


def collect(time_budget: float = TIME_BUDGET) -> tuple[list[Target], tuple[int, int]]:
    """Targets for the current foreground window + taskbar, and the UIA
    coordinate space they're in. ([], (0, 0)) when unavailable."""
    if os.name != "nt" or os.getenv("COMPUTER_USE_MARKS", "on").lower() == "off":
        return [], (0, 0)
    box: dict = {}

    def work():
        try:
            box["space"] = _uia_space()
            box["raw"] = _raw_elements(_foreground_and_taskbar())
        except Exception as exc:
            box["error"] = exc

    thread = threading.Thread(target=work, name="ui-targets", daemon=True)
    thread.start()
    thread.join(time_budget)
    if thread.is_alive() or "raw" not in box:
        return [], (0, 0)
    return build_targets(box["raw"], box["space"]), box["space"]


# -- drawing -----------------------------------------------------------------------

_COLORS = ["#ff2d55", "#0a84ff", "#30d158", "#ff9f0a", "#bf5af2", "#64d2ff", "#ffd60a"]


def draw_marks(image, targets: list[Target], space: tuple[int, int]):
    """Return a copy of ``image`` with a numbered box on every target."""
    if not targets or not space[0]:
        return image
    from PIL import ImageDraw, ImageFont

    img = image.convert("RGB").copy()
    sx, sy = img.width / space[0], img.height / space[1]
    draw = ImageDraw.Draw(img)
    size = max(12, int(img.width / 110))
    try:
        font = ImageFont.truetype("arialbd.ttf", size)
    except Exception:
        font = ImageFont.load_default()
    for t in targets:
        color = _COLORS[t.mark % len(_COLORS)]
        box = (t.left * sx, t.top * sy, t.right * sx, t.bottom * sy)
        draw.rectangle(box, outline=color, width=2)
        text = str(t.mark)
        tw = draw.textlength(text, font=font) if hasattr(draw, "textlength") else size * len(text)
        lx, ly = box[0], max(box[1] - size - 2, 0)
        draw.rectangle((lx, ly, lx + tw + 4, ly + size + 2), fill=color)
        draw.text((lx + 2, ly), text, fill="white", font=font)
    return img


def legend(targets: list[Target], limit: int = MAX_TARGETS) -> str:
    return "\n".join(t.label() for t in targets[:limit])
