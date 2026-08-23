"""Hardware-free UI backend used by focused tests."""

from core import UIMode, VoiceState

from .widgets import WidgetManager


class MockUIBackend:
    def __init__(self):
        self.mode = UIMode.MINIMIZED
        self.voice = VoiceState.SLEEPING
        self.suspended = True
        self.widgets = WidgetManager()

    def show(self) -> None:
        self.mode = UIMode.FULL_DASHBOARD
        self.suspended = False

    def minimize(self) -> None:
        self.mode = UIMode.MINIMIZED
        self.suspended = True

    def pin_orb(self) -> None:
        self.mode = UIMode.ORB
        self.suspended = False

    def set_voice(self, state: VoiceState) -> None:
        self.voice = state
