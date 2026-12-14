"""Unit tests for away categorization helpers (no UI)."""
import unittest
from unittest import mock

from tracker import away_prompt
from tracker.classifier import IDLE_REASON_BREAK, IDLE_REASON_IDLE, IDLE_REASON_LUNCH, MEETING_APP


class _FakeState:
    """Minimal stand-in for TrackerState.resolve_away behaviour checks."""

    def __init__(self):
        self.active = []
        self.unprod = []
        self.start_set = False

    def set_start_time_if_needed(self):
        self.start_set = True

    def accumulate(self, app_key, seconds):
        self.active.append((app_key, seconds))

    def accumulate_unproductive(self, reason, seconds):
        self.unprod.append((reason, seconds))

    def resolve_away(self, seconds, min_prompt_seconds, *, from_lock=True):
        # Mirror TrackerState.resolve_away
        if seconds <= 0:
            return
        if seconds < min_prompt_seconds:
            if from_lock:
                self.accumulate_unproductive(IDLE_REASON_BREAK, seconds)
            else:
                self.accumulate_unproductive(IDLE_REASON_IDLE, seconds)
            return

        choice = away_prompt.ask_away_reason(seconds)

        if choice == away_prompt.CHOICE_MEETING:
            self.set_start_time_if_needed()
            self.accumulate(MEETING_APP, seconds)
        elif choice == away_prompt.CHOICE_LUNCH:
            self.accumulate_unproductive(IDLE_REASON_LUNCH, seconds)
        elif choice == away_prompt.CHOICE_IDLE:
            self.accumulate_unproductive(IDLE_REASON_IDLE, seconds)
        else:
            self.accumulate_unproductive(IDLE_REASON_BREAK, seconds)


class TestResolveAway(unittest.TestCase):
    def test_short_lock_away_auto_break(self):
        state = _FakeState()
        state.resolve_away(60, min_prompt_seconds=120, from_lock=True)
        self.assertEqual(state.unprod, [(IDLE_REASON_BREAK, 60)])
        self.assertEqual(state.active, [])

    def test_short_idle_away_stays_idle(self):
        state = _FakeState()
        state.resolve_away(120, min_prompt_seconds=300, from_lock=False)
        self.assertEqual(state.unprod, [(IDLE_REASON_IDLE, 120)])
        self.assertEqual(state.active, [])

    @mock.patch("tracker.away_prompt.ask_away_reason", return_value="Meeting")
    def test_meeting_counts_productive(self, _mock_ask):
        state = _FakeState()
        state.resolve_away(300, min_prompt_seconds=120, from_lock=True)
        self.assertEqual(state.active, [(MEETING_APP, 300)])
        self.assertTrue(state.start_set)
        self.assertEqual(state.unprod, [])

    @mock.patch("tracker.away_prompt.ask_away_reason", return_value="Lunch")
    def test_lunch_counts_unproductive(self, _mock_ask):
        state = _FakeState()
        state.resolve_away(1800, min_prompt_seconds=120, from_lock=True)
        self.assertEqual(state.unprod, [(IDLE_REASON_LUNCH, 1800)])
        self.assertEqual(state.active, [])

    @mock.patch("tracker.away_prompt.ask_away_reason", return_value="Break")
    def test_break_counts_unproductive(self, _mock_ask):
        state = _FakeState()
        state.resolve_away(300, min_prompt_seconds=120, from_lock=True)
        self.assertEqual(state.unprod, [(IDLE_REASON_BREAK, 300)])

    @mock.patch("tracker.away_prompt.ask_away_reason", return_value="Idle")
    def test_idle_choice_counts_idle(self, _mock_ask):
        state = _FakeState()
        state.resolve_away(300, min_prompt_seconds=60, from_lock=True)
        self.assertEqual(state.unprod, [(IDLE_REASON_IDLE, 300)])
        self.assertEqual(state.active, [])

    @mock.patch("tracker.away_prompt.ask_away_reason", return_value="Lunch")
    def test_long_idle_away_prompts(self, mock_ask):
        state = _FakeState()
        state.resolve_away(400, min_prompt_seconds=300, from_lock=False)
        mock_ask.assert_called_once_with(400)
        self.assertEqual(state.unprod, [(IDLE_REASON_LUNCH, 400)])


if __name__ == "__main__":
    unittest.main()
