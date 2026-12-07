"""Jarvis as a real Windows app (2026-11-07).

* Its own taskbar identity (AppUserModelID "Yash.Jarvis"), so Windows shows
  "Jarvis" with the orb icon instead of grouping it under Python.
* The orb icon, drawn from the same colours as the on-screen orb, for the
  taskbar button, the window, the tray, the Start menu and the desktop.
* The taskbar/tray orb changes colour with Jarvis's state (listening,
  thinking, speaking), like the orb on screen.
* Start-menu + desktop shortcuts, so Jarvis can be searched, pinned and
  launched like any app. Pinning the running taskbar button relaunches
  Jarvis properly (through the watchdog), not bare Python.
"""
from __future__ import annotations

import math
import os
import subprocess
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets"
APP_ID = "Yash.Jarvis.Assistant"
APP_NAME = "Jarvis"
ICON = ASSETS / "jarvis.ico"

# Same colours as PALETTE in ui_system/companion.js.
PALETTE = {
    "idle":      [(70, 140, 255), (40, 210, 255), (130, 90, 255)],
    "listening": [(40, 200, 255), (70, 140, 255), (120, 230, 255)],
    "thinking":  [(140, 90, 255), (70, 120, 255), (220, 80, 220)],
    "speaking":  [(255, 70, 110), (70, 150, 255), (40, 220, 255)],
    "error":     [(255, 70, 90), (255, 120, 80), (160, 40, 60)],
}
STATES = tuple(PALETTE)


# ------------------------------------------------------------ drawing

def orb_image(size: int = 256, state: str = "idle", glow: bool = True):
    """A glowing orb: soft halo, colour blobs mixed inside a sphere, a light
    core and a glossy highlight. Drawn 4x larger then scaled down."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    S = size * 4
    a, b, c = PALETTE.get(state, PALETTE["idle"])
    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    cx = cy = S / 2
    r = S * (0.40 if glow else 0.47)

    if glow:  # outer halo
        halo = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        ImageDraw.Draw(halo).ellipse((cx - r * 1.12, cy - r * 1.12, cx + r * 1.12, cy + r * 1.12), fill=a + (150,))
        canvas = Image.alpha_composite(canvas, halo.filter(ImageFilter.GaussianBlur(S * 0.05)))

    body = Image.new("RGBA", (S, S), (8, 12, 28, 255))
    blobs = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(blobs)
    for col, ang, rad in ((a, 210, 0.85), (b, 330, 0.8), (c, 90, 0.75)):
        bx = cx + math.cos(math.radians(ang)) * r * 0.42
        by = cy + math.sin(math.radians(ang)) * r * 0.42
        d.ellipse((bx - r * rad, by - r * rad, bx + r * rad, by + r * rad), fill=col + (235,))
    blobs = blobs.filter(ImageFilter.GaussianBlur(S * 0.07))
    body = Image.alpha_composite(body, blobs)
    core = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(core).ellipse((cx - r * 0.38, cy - r * 0.38, cx + r * 0.38, cy + r * 0.38), fill=(235, 248, 255, 200))
    body = Image.alpha_composite(body, core.filter(ImageFilter.GaussianBlur(S * 0.06)))
    shine = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(shine).ellipse((cx - r * 0.55, cy - r * 0.86, cx + r * 0.3, cy - r * 0.36), fill=(255, 255, 255, 90))
    body = Image.alpha_composite(body, shine.filter(ImageFilter.GaussianBlur(S * 0.03)))

    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).ellipse((cx - r, cy - r, cx + r, cy + r), fill=255)
    body.putalpha(ImageChops.multiply(body.getchannel("A"), mask))
    rim = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(rim).ellipse((cx - r, cy - r, cx + r, cy + r), outline=b + (170,), width=max(2, int(S * 0.012)))
    canvas = Image.alpha_composite(canvas, body)
    canvas = Image.alpha_composite(canvas, rim)
    return canvas.resize((size, size), Image.LANCZOS)


def icon_path(state: str = "idle") -> Path:
    """The .ico for a state, created on first use (16-256 px)."""
    state = state if state in PALETTE else "idle"
    path = ICON if state == "idle" else ASSETS / f"jarvis_{state}.ico"
    if not path.exists():
        ASSETS.mkdir(exist_ok=True)
        # Small sizes without the halo so the orb fills the taskbar slot.
        sizes = (16, 20, 24, 32, 40, 48, 64, 128, 256)
        imgs = [orb_image(z, state, glow=z >= 64) for z in sizes]
        imgs[-1].save(path, format="ICO", sizes=[(z, z) for z in sizes], append_images=imgs[:-1])
        orb_image(256, state, glow=False).save(path.with_suffix(".png"))
    return path


def ensure_icons() -> None:
    for s in STATES:
        try:
            icon_path(s)
        except Exception as exc:
            print(f"[app] icon {s} failed: {exc}")


# ------------------------------------------------------------ Windows identity

def set_process_app_id() -> None:
    """Call before any window exists: taskbar groups under Jarvis."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception as exc:
        print(f"[app] app id: {exc}")


def _launch_command() -> tuple[str, str]:
    wscript = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "wscript.exe")
    return wscript, f'"{ROOT / "start_jarvis.vbs"}"'


_hicons: dict = {}


def _load_hicon(state: str, size: int):
    import ctypes
    key = (state, size)
    if key not in _hicons:
        u = ctypes.windll.user32
        u.LoadImageW.restype = ctypes.c_void_p
        u.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        _hicons[key] = u.LoadImageW(None, str(icon_path(state)), 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
    return _hicons[key]


def set_window_icon(hwnd: int, state: str = "idle") -> None:
    """The taskbar button / Alt-Tab icon of the Jarvis window."""
    if os.name != "nt" or not hwnd:
        return
    try:
        import ctypes
        u = ctypes.windll.user32
        u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]
        big = u.GetSystemMetrics(11)   # SM_CXICON
        small = u.GetSystemMetrics(49)  # SM_CXSMICON
        u.SendMessageW(hwnd, 0x0080, 1, _load_hicon(state, max(big, 32)))   # WM_SETICON ICON_BIG
        u.SendMessageW(hwnd, 0x0080, 0, _load_hicon(state, max(small, 16)))  # ICON_SMALL
    except Exception as exc:
        print(f"[app] window icon: {exc}")


def brand_window(hwnd: int) -> None:
    """Give the window Jarvis's identity, and make 'Pin to taskbar' on it
    relaunch Jarvis the proper way."""
    if os.name != "nt" or not hwnd:
        return
    set_window_icon(hwnd, "idle")
    try:
        import pythoncom
        from win32com.propsys import propsys, pscon
        pythoncom.CoInitialize()
        store = propsys.SHGetPropertyStoreForWindow(hwnd, propsys.IID_IPropertyStore)
        exe, args = _launch_command()
        for key, val in ((pscon.PKEY_AppUserModel_ID, APP_ID),
                         (pscon.PKEY_AppUserModel_RelaunchCommand, f'"{exe}" {args}'),
                         (pscon.PKEY_AppUserModel_RelaunchDisplayNameResource, APP_NAME),
                         (pscon.PKEY_AppUserModel_RelaunchIconResource, f"{ICON},0")):
            store.SetValue(key, propsys.PROPVARIANTType(val, pythoncom.VT_LPWSTR))
        store.Commit()
    except Exception as exc:
        print(f"[app] window relaunch info: {exc}")


_last_state = {"v": None}
_state_lock = threading.Lock()


def show_state(hwnd: int, state: str, tray=None) -> None:
    """Recolour the taskbar + tray orb to match Jarvis's state."""
    state = (state or "idle").lower()
    if state not in PALETTE:
        state = "idle"
    with _state_lock:
        if _last_state["v"] == state:
            return
        _last_state["v"] = state
    set_window_icon(hwnd, state)
    if tray is not None:
        try:
            tray.set_state(state)
        except Exception:
            pass


# ------------------------------------------------------------ shortcuts

def _shortcut_targets() -> list[Path]:
    appdata = Path(os.environ.get("APPDATA", ""))
    home = Path(os.environ.get("USERPROFILE", ""))
    out = [appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / f"{APP_NAME}.lnk"]
    for desk in (home / "OneDrive" / "Desktop", home / "Desktop"):
        if desk.is_dir():
            out.append(desk / f"{APP_NAME}.lnk")
            break
    return out


def install_shortcuts(force: bool = False) -> list[str]:
    """Start-menu (searchable, pinnable) + desktop shortcuts with the orb
    icon and Jarvis's app id. Idempotent; re-run with force=True to update."""
    if os.name != "nt":
        return []
    made = []
    try:
        import pythoncom
        from win32com.propsys import propsys, pscon
        from win32com.shell import shell
        pythoncom.CoInitialize()
        exe, args = _launch_command()
        for path in _shortcut_targets():
            new_link = lambda: pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                                          pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
            if path.exists() and not force:
                try:  # an older "Jarvis" shortcut without the orb gets replaced
                    old = new_link()
                    old.QueryInterface(pythoncom.IID_IPersistFile).Load(str(path))
                    ours = Path(old.GetIconLocation()[0] or "x").name.lower() == ICON.name
                    del old
                    if ours:
                        continue
                except Exception:
                    continue
            link = new_link()
            path.parent.mkdir(parents=True, exist_ok=True)
            link.SetPath(exe)
            link.SetArguments(args)
            link.SetWorkingDirectory(str(ROOT))
            link.SetIconLocation(str(icon_path("idle")), 0)
            link.SetDescription("Jarvis - your assistant")
            store = link.QueryInterface(propsys.IID_IPropertyStore)
            store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(APP_ID, pythoncom.VT_LPWSTR))
            store.Commit()
            link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(path), 0)
            made.append(str(path))
    except Exception as exc:
        print(f"[app] shortcuts: {exc}")
    if made:
        print(f"[app] shortcuts created: {made}")
    return made


def setup_in_background() -> None:
    """Icons + shortcuts, off the startup path."""
    def run():
        ensure_icons()
        install_shortcuts()
    threading.Thread(target=run, name="app-identity", daemon=True).start()
