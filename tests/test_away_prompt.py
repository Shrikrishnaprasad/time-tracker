"""Unit tests for away categorization helpers (no UI)."""
import unittest
from unittest import mock

from tracker import away_prompt
from tracker.classifier import IDLE_REASON_BREAK, IDLE_REASON_LUNCH, MEETING_APP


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

    def resolve_away(self, seconds, min_prompt_seconds):
        # Mirror TrackerState.resolve_away
        if seconds <= 0:
            return
        if seconds < min_prompt_seconds:
            choice = away_prompt.CHOICE_BREAK
        else:
            choice = away_prompt.ask_away_reason(seconds)

        if choice == away_prompt.CHOICE_MEETING:
            self.set_start_time_if_needed()
            self.accumulate(MEETING_APP, seconds)
        elif choice == away_prompt.CHOICE_LUNCH:
            self.accumulate_unproductive(IDLE_REASON_LUNCH, seconds)
        else:
            self.accumulate_unproductive(IDLE_REASON_BREAK, seconds)


class TestResolveAway(unittest.TestCase):
    def test_short_away_auto_break(self):
        state = _FakeState()
        state.resolve_away(60, min_prompt_seconds=120)
        self.assertEqual(state.unprod, [(IDLE_REASON_BREAK, 60)])
        self.assertEqual(state.active, [])

    @mock.patch("tracker.away_prompt.ask_away_reason", return_value="Meeting")
    def test_meeting_counts_productive(self, _mock_ask):
        state = _FakeState()
        state.resolve_away(300, min_prompt_seconds=120)
        self.assertEqual(state.active, [(MEETING_APP, 300)])
        self.assertTrue(state.start_set)
        self.assertEqual(state.unprod, [])

    @mock.patch("tracker.away_prompt.ask_away_reason", return_value="Lunch")
    def test_lunch_counts_unproductive(self, _mock_ask):
        state = _FakeState()
        state.resolve_away(1800, min_prompt_seconds=120)
        self.assertEqual(state.unprod, [(IDLE_REASON_LUNCH, 1800)])
        self.assertEqual(state.active, [])

    @mock.patch("tracker.away_prompt.ask_away_reason", return_value="Break")
    def test_break_counts_unproductive(self, _mock_ask):
        state = _FakeState()
        state.resolve_away(300, min_prompt_seconds=120)
        self.assertEqual(state.unprod, [(IDLE_REASON_BREAK, 300)])


if __name__ == "__main__":
    unittest.main()
