import threading
import unittest

from core import (
    InvalidStateTransition,
    LifecycleState,
    StateManager,
    UIMode,
    VoiceState,
    new_plan_id,
    new_request_id,
    new_session_id,
    new_task_id,
)


class StateManagerTests(unittest.TestCase):
    def test_defaults_match_voice_first_startup(self):
        state = StateManager().snapshot()

        self.assertIs(state.lifecycle, LifecycleState.STARTING)
        self.assertIs(state.ui_mode, UIMode.MINIMIZED)
        self.assertIs(state.voice_state, VoiceState.SLEEPING)

    def test_voice_changes_never_change_ui_mode(self):
        manager = StateManager()

        for voice_state in (
            VoiceState.WAKING,
            VoiceState.LISTENING,
            VoiceState.THINKING,
            VoiceState.SPEAKING,
            VoiceState.INTERRUPTED,
        ):
            manager.set_voice_state(voice_state)
            self.assertIs(manager.snapshot().ui_mode, UIMode.MINIMIZED)

    def test_valid_ui_transition_emits_event(self):
        manager = StateManager()
        events = []
        manager.subscribe(events.append)

        manager.set_ui_mode(UIMode.FULL_DASHBOARD, reason="explicit_test")

        self.assertIs(manager.snapshot().ui_mode, UIMode.FULL_DASHBOARD)
        self.assertEqual(events[0].reason, "explicit_test")
        self.assertEqual(events[0].changed_fields, frozenset({"ui_mode"}))

    def test_invalid_ui_transition_is_rejected(self):
        manager = StateManager()
        manager.set_ui_mode(UIMode.ORB)

        with self.assertRaises(InvalidStateTransition):
            manager.set_ui_mode(UIMode.WIDGETS)

        self.assertIs(manager.snapshot().ui_mode, UIMode.ORB)

    def test_session_and_request_lifecycle(self):
        manager = StateManager()

        session_id = manager.start_session()
        request_id = manager.begin_request()

        self.assertEqual(manager.snapshot().session_id, session_id)
        self.assertEqual(manager.snapshot().request_id, request_id)
        manager.complete_request()
        self.assertIsNone(manager.snapshot().request_id)
        manager.end_session()
        self.assertIsNone(manager.snapshot().session_id)

    def test_concurrent_requests_are_serialized(self):
        manager = StateManager()
        threads = [threading.Thread(target=manager.begin_request) for _ in range(40)]

        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        self.assertEqual(manager.snapshot().version, 40)
        self.assertIsNotNone(manager.snapshot().request_id)

    def test_active_project_is_part_of_runtime_state(self):
        manager = StateManager()

        manager.set_active_project("project_123")

        self.assertEqual(manager.snapshot().active_project, "project_123")


class IdentifierTests(unittest.TestCase):
    def test_identifiers_are_prefixed_and_unique(self):
        factories = (
            (new_request_id, "req_"),
            (new_session_id, "session_"),
            (new_plan_id, "plan_"),
            (new_task_id, "task_"),
        )

        for factory, prefix in factories:
            first = factory()
            second = factory()
            self.assertTrue(first.startswith(prefix))
            self.assertNotEqual(first, second)


if __name__ == "__main__":
    unittest.main()
