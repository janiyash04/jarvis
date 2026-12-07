"""Companion UI geometry (ui_companion.py, 2026-11-07)."""
import ui_companion as uc

WORK = (0, 0, 1920, 1040)


def test_orb_defaults_to_bottom_right_above_taskbar():
    x, y = uc.default_orb_xy(WORK)
    assert (x, y) == (1920 - uc.ORB - uc.MARGIN, 1040 - uc.ORB - uc.MARGIN)


def test_pill_and_panel_grow_out_of_the_orb_corner():
    orb = uc.default_orb_xy(WORK)
    ox, oy, ow, oh = uc.geometry("orb", orb, WORK)
    px, py, pw, ph = uc.geometry("panel", orb, WORK)
    assert px + pw == ox + ow and py + ph == oy + oh      # bottom-right aligned
    lx, ly, lw, lh = uc.geometry("pill", orb, WORK)
    assert lx + lw == ox + ow and ly + lh == oy + oh
    # orb dragged to the top-left: panel opens down and to the right
    tx, ty, tw, th = uc.geometry("panel", (10, 10), WORK)
    assert tx == 10 and ty == 10


def test_geometry_stays_on_screen():
    for layout in ("orb", "pill", "panel"):
        x, y, w, h = uc.geometry(layout, (5000, -300), WORK)
        assert 0 <= x and x + w <= 1920 and 0 <= y and y + h <= 1040
    assert uc.geometry("full", (0, 0), WORK) == WORK


def test_fullscreen_detection():
    mon = (0, 0, 1920, 1080)
    assert uc.is_fullscreen((0, 0, 1920, 1080), mon, "UnityWndClass")
    assert not uc.is_fullscreen((0, 0, 1920, 1040), mon, "Chrome_WidgetWin_1")
    assert not uc.is_fullscreen((0, 0, 1920, 1080), mon, "Progman")


def test_corner_radius():
    assert uc.corner_radius("orb", 96, 96) == 96
    assert uc.corner_radius("pill", 440, 76) == 76
    assert uc.corner_radius("full", 10, 10) == 0
