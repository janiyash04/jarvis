import threading
import unittest
from unittest import mock

import game_mode
import app_identity


class GameModeTests(unittest.TestCase):
    def tearDown(self):
        game_mode._active = False
        game_mode._forced = None

    def test_enter_and_leave(self):
        with mock.patch.object(game_mode, "unload_ollama", return_value=["nomic-embed-text"]):
            r = game_mode.enter("test")
        self.assertTrue(game_mode.active())
        self.assertIn("nomic-embed-text", r["message"])
        self.assertIn("already", game_mode.enter("again")["message"])
        game_mode.leave("test")
        self.assertFalse(game_mode.active())

    def test_set_modes(self):
        with mock.patch.object(game_mode, "unload_ollama", return_value=[]):
            game_mode.set_game_mode("on")
        self.assertTrue(game_mode.active())
        self.assertTrue(game_mode._forced)
        game_mode.set_game_mode("off")
        self.assertFalse(game_mode.active())
        game_mode.set_game_mode("auto")
        self.assertIsNone(game_mode._forced)

    def test_embed_skipped_while_gaming(self):
        import semantic_memory
        game_mode._active = True
        self.assertIsNone(semantic_memory.embed("hello"))

    def test_sleep_not_due_while_gaming(self):
        import datetime
        import sleep_mode
        night = datetime.datetime(2026, 11, 8, 3, 0)
        self.assertTrue(sleep_mode.due(night, last="", idle_seconds=99999))
        game_mode._active = True
        self.assertFalse(sleep_mode.due(night, last="", idle_seconds=99999))

    def test_status_shape(self):
        s = game_mode.game_mode_status()
        self.assertIn("active", s)
        self.assertIn("Game mode is", s["message"])

    def test_unload_ollama_no_server(self):
        with mock.patch.object(game_mode, "_ollama_url", return_value="http://127.0.0.1:9"):
            self.assertEqual(game_mode.unload_ollama(), [])

    def test_watcher_off_setting(self):
        with mock.patch.dict("os.environ", {"GAME_MODE": "off"}):
            game_mode.start_watcher(threading.Event())  # returns without a thread


class AppIdentityTests(unittest.TestCase):
    def test_orb_image_every_state(self):
        for s in app_identity.STATES:
            img = app_identity.orb_image(32, s)
            self.assertEqual(img.size, (32, 32))
            self.assertEqual(img.mode, "RGBA")
            self.assertEqual(img.getpixel((0, 0))[3], 0)        # transparent corner
            self.assertGreater(img.getpixel((16, 16))[3], 200)  # solid centre

    def test_states_differ(self):
        a = app_identity.orb_image(32, "idle").getpixel((10, 20))
        b = app_identity.orb_image(32, "speaking").getpixel((10, 20))
        self.assertNotEqual(a, b)

    def test_palette_matches_companion_js(self):
        js = open("ui_system/companion.js", encoding="utf-8").read()
        self.assertIn("idle:      [[70, 140, 255], [40, 210, 255], [130, 90, 255]]", js)

    def test_tray_builds_menu(self):
        try:
            import tray
        except ImportError:
            self.skipTest("pystray only on Windows")
        t = tray.JarvisTray(on_quit=lambda: None, actions={"open": lambda: None, "talk": lambda: None})
        t.set_state("thinking")
        self.assertIn("thinking", t._images)


if __name__ == "__main__":
    unittest.main()
