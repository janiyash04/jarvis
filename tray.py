"""
The tray icon near the clock: the same orb as on screen (it changes colour
with Jarvis's state), a click opens Jarvis, and the right-click menu has the
everyday controls. 2026-11-07: rebuilt from the old blue "J" dot.
"""

import pystray
from PIL import Image, ImageDraw


def _fallback_image():
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse((6, 6, 58, 58), fill=(0, 140, 255, 255))
    return img


def _orb(state: str = "idle"):
    try:
        import app_identity
        return app_identity.orb_image(64, state, glow=False)
    except Exception:
        return _fallback_image()


class JarvisTray:
    def __init__(self, on_quit, actions=None):
        """actions: optional {"open", "talk", "dashboard", "restart"} callables."""
        self._on_quit = on_quit
        self._actions = actions or {}
        self._images = {}
        self.icon = pystray.Icon("Jarvis", self._image("idle"), "Jarvis - starting...", menu=self._menu())

    def set_actions(self, actions) -> None:
        self._actions.update(actions or {})
        try:
            self.icon.menu = self._menu()
            self.icon.update_menu()
        except Exception:
            pass

    def _image(self, state):
        if state not in self._images:
            self._images[state] = _orb(state)
        return self._images[state]

    def _do(self, name):
        def run(icon=None, item=None):
            fn = self._actions.get(name)
            if fn:
                try:
                    fn()
                except Exception as exc:
                    print(f"[tray] {name} failed: {exc}")
        return run

    def _game_checked(self, item):
        try:
            import game_mode
            return game_mode.active()
        except Exception:
            return False

    def _toggle_game(self, icon, item):
        try:
            import game_mode
            game_mode.set_game_mode("off" if game_mode.active() else "on")
        except Exception as exc:
            print(f"[tray] game mode: {exc}")

    def _menu(self):
        M = pystray.MenuItem
        items = [M("Open Jarvis", self._do("open"), default=True)]
        if "talk" in self._actions:
            items.append(M("Talk to Jarvis", self._do("talk")))
        if "dashboard" in self._actions:
            items.append(M("Dashboard", self._do("dashboard")))
        items += [pystray.Menu.SEPARATOR,
                  M("Game mode (free memory)", self._toggle_game, checked=self._game_checked)]
        if "restart" in self._actions:
            items.append(M("Restart Jarvis", self._do("restart")))
        items.append(M("Quit Jarvis", self._quit))
        return pystray.Menu(*items)

    def _quit(self, icon, item):
        self._on_quit()
        icon.stop()

    def set_state(self, state: str) -> None:
        try:
            self.icon.icon = self._image(state)
        except Exception:
            pass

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
