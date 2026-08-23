"""
A small system tray icon so Jarvis can run with no console window while
still showing status (near the clock) and giving you a way to quit it.
"""

import pystray
from PIL import Image, ImageDraw


def _make_icon_image():
    img = Image.new("RGB", (64, 64), "black")
    d = ImageDraw.Draw(img)
    d.ellipse((6, 6, 58, 58), fill=(0, 140, 255))
    d.text((24, 20), "J", fill="white")
    return img


class JarvisTray:
    def __init__(self, on_quit):
        self._on_quit = on_quit
        self.icon = pystray.Icon(
            "Jarvis",
            _make_icon_image(),
            "Jarvis - starting...",
            menu=pystray.Menu(pystray.MenuItem("Quit Jarvis", self._quit)),
        )

    def _quit(self, icon, item):
        self._on_quit()
        icon.stop()

    def set_status(self, text: str) -> None:
        try:
            self.icon.title = f"Jarvis - {text}"[:127]
        except Exception:
            pass

    def notify(self, message: str) -> None:
        try:
            self.icon.notify(message, "Jarvis")
        except Exception:
            pass  # tray notifications aren't available on every Windows setup

    def run(self, setup) -> None:
        """Blocks. `setup(icon)` is called once the tray icon is ready — start
        Jarvis's background thread from inside it, per pystray's recommended
        pattern."""
        self.icon.run(setup=setup)

    def stop(self) -> None:
        self.icon.stop()
