"""Unit tests for tracker.classifier – pure, no Windows APIs required."""
import datetime
import unittest

from tracker.classifier import (
    IDLE_REASON_IDLE,
    IDLE_REASON_LOCKED,
    IDLE_REASON_SLEEP,
    OTHER_APP,
    SystemSnapshot,
    TickResult,
    classify,
)

IGNORED = frozenset(["explorer.exe", "logonui.exe", "lockapp.exe"])
POLL = 10
IDLE_THRESH = 300  # 5 minutes in seconds

_T0 = datetime.datetime(2026, 12, 11, 9, 0, 0)
_T1 = datetime.datetime(2026, 12, 11, 9, 0, 10)  # normal next tick (+10s)


def _snap(
    idle=0.0,
    exe="chrome.exe",
    app="Google Chrome",
    locked=False,
    t_fg=False,
    t_mic=False,
    ts=_T1,
) -> SystemSnapshot:
    return SystemSnapshot(
        idle_seconds=idle,
        foreground_exe=exe,
        foreground_app=app,
        screen_locked=locked,
        teams_foreground=t_fg,
        teams_mic_active=t_mic,
        timestamp=ts,
    )


def _classify(snap, prev=_T0) -> TickResult:
    return classify(
        snap=snap,
        prev_timestamp=prev,
        idle_threshold_seconds=IDLE_THRESH,
        poll_interval_seconds=POLL,
        ignored_exes_lower=IGNORED,
    )


class TestActiveIdle(unittest.TestCase):
    def test_active_with_input(self):
        r = _classify(_snap(idle=5.0))
        self.assertTrue(r.active)
        self.assertEqual(r.app_key, "Google Chrome")
        self.assertIsNone(r.idle_reason)
        self.assertEqual(r.seconds, POLL)

    def test_idle_no_input_no_teams(self):
        r = _classify(_snap(idle=400.0))  # over threshold
        self.assertFalse(r.active)
        self.assertIsNone(r.app_key)
        self.assertEqual(r.idle_reason, IDLE_REASON_IDLE)
        self.assertEqual(r.seconds, POLL)

    def test_idle_at_exactly_threshold(self):
        # Idle == threshold: still active (<=)
        r = _classify(_snap(idle=300.0))
        self.assertTrue(r.active)

    def test_idle_just_over_threshold(self):
        r = _classify(_snap(idle=301.0))
        self.assertFalse(r.active)
        self.assertEqual(r.idle_reason, IDLE_REASON_IDLE)


class TestTeamsCredit(unittest.TestCase):
    def test_teams_foreground_no_input(self):
        r = _classify(_snap(idle=400.0, t_fg=True, exe="teams.exe", app="Microsoft Teams"))
        self.assertTrue(r.active)
        # With Teams foreground and no recent input → credit Teams
        self.assertEqual(r.app_key, "Microsoft Teams")

    def test_teams_mic_active_no_input_locked(self):
        r = _classify(_snap(idle=400.0, t_fg=False, t_mic=True, locked=True))
        self.assertTrue(r.active)
        self.assertEqual(r.app_key, "Microsoft Teams")

    def test_teams_mic_locked_credits_teams(self):
        r = _classify(_snap(locked=True, t_mic=True, idle=0.0))
        self.assertTrue(r.active)
        self.assertEqual(r.app_key, "Microsoft Teams")

    def test_locked_no_teams_is_idle(self):
        r = _classify(_snap(locked=True, t_mic=False, t_fg=False, idle=0.0))
        self.assertFalse(r.active)
        self.assertEqual(r.idle_reason, IDLE_REASON_LOCKED)
        self.assertEqual(r.seconds, POLL)

    def test_teams_mic_active_with_input_credits_teams(self):
        # Active call → Teams gets credit even while typing in another app
        r = _classify(_snap(idle=5.0, t_mic=True, exe="chrome.exe", app="Google Chrome"))
        self.assertTrue(r.active)
        self.assertEqual(r.app_key, "Microsoft Teams")

    def test_teams_mic_active_no_input_unlocked(self):
        r = _classify(_snap(idle=400.0, t_mic=True, t_fg=False, locked=False))
        self.assertTrue(r.active)
        self.assertEqual(r.app_key, "Microsoft Teams")


class TestIgnoredProcesses(unittest.TestCase):
    def test_explorer_goes_to_other(self):
        r = _classify(_snap(idle=0.0, exe="explorer.exe", app="Windows Explorer"))
        self.assertTrue(r.active)
        self.assertEqual(r.app_key, OTHER_APP)

    def test_logonui_goes_to_other(self):
        r = _classify(_snap(idle=0.0, exe="logonui.exe", app="Logon UI"))
        self.assertEqual(r.app_key, OTHER_APP)


class TestSleepGapDetection(unittest.TestCase):
    def test_large_gap_is_idle(self):
        # Gap of 120s when poll=10 → 12× > 3× threshold → Sleep
        big_gap_ts = datetime.datetime(2026, 12, 11, 9, 2, 0)  # 120s after _T0
        r = _classify(_snap(idle=0.0, ts=big_gap_ts), prev=_T0)
        self.assertFalse(r.active)
        self.assertEqual(r.idle_reason, IDLE_REASON_SLEEP)
        self.assertEqual(r.seconds, 120)

    def test_normal_gap_is_active(self):
        r = _classify(_snap(idle=0.0, ts=_T1), prev=_T0)
        self.assertTrue(r.active)

    def test_first_tick_no_prev(self):
        # No previous timestamp → no gap check → classify normally
        r = _classify(_snap(idle=0.0), prev=None)
        self.assertTrue(r.active)


if __name__ == "__main__":
    unittest.main()
