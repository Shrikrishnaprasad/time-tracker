"""Unit tests for tracker.day – pure date logic."""
import datetime
import unittest

from tracker.day import (
    format_duration,
    format_duration_hms,
    is_new_day,
    logical_date,
    logical_date_for,
)

CUTOFF = 4  # hours


class TestLogicalDate(unittest.TestCase):
    def _ld(self, dt: datetime.datetime) -> datetime.date:
        return logical_date(CUTOFF, now=lambda: dt)

    def test_morning_before_cutoff_is_previous_day(self):
        # 2026-12-12 02:30 AM → logical date = 2026-12-11
        dt = datetime.datetime(2026, 12, 12, 2, 30)
        self.assertEqual(self._ld(dt), datetime.date(2026, 12, 11))

    def test_exactly_at_cutoff_is_new_day(self):
        # 2026-12-12 04:00 AM → logical date = 2026-12-12
        dt = datetime.datetime(2026, 12, 12, 4, 0, 0)
        self.assertEqual(self._ld(dt), datetime.date(2026, 12, 12))

    def test_just_before_cutoff_is_previous_day(self):
        dt = datetime.datetime(2026, 12, 12, 3, 59, 59)
        self.assertEqual(self._ld(dt), datetime.date(2026, 12, 11))

    def test_afternoon_same_day(self):
        dt = datetime.datetime(2026, 12, 11, 15, 0)
        self.assertEqual(self._ld(dt), datetime.date(2026, 12, 11))

    def test_just_before_midnight_same_day(self):
        # 23:59 on Dec 11 → still Dec 11
        dt = datetime.datetime(2026, 12, 11, 23, 59)
        self.assertEqual(self._ld(dt), datetime.date(2026, 12, 11))

    def test_midnight_same_day(self):
        # 00:00 on Dec 12 → still Dec 11 (before cutoff)
        dt = datetime.datetime(2026, 12, 12, 0, 0)
        self.assertEqual(self._ld(dt), datetime.date(2026, 12, 11))

    def test_logical_date_for_matches_logical_date(self):
        dt = datetime.datetime(2026, 12, 12, 2, 0)
        self.assertEqual(logical_date_for(dt, CUTOFF), self._ld(dt))


class TestIsNewDay(unittest.TestCase):
    def test_same_logical_day(self):
        last = datetime.datetime(2026, 12, 11, 10, 0)
        now = datetime.datetime(2026, 12, 11, 15, 0)
        self.assertFalse(is_new_day(last, CUTOFF, now=lambda: now))

    def test_past_midnight_same_logical_day(self):
        last = datetime.datetime(2026, 12, 11, 23, 0)
        now = datetime.datetime(2026, 12, 12, 1, 0)   # still before cutoff
        self.assertFalse(is_new_day(last, CUTOFF, now=lambda: now))

    def test_after_cutoff_new_day(self):
        last = datetime.datetime(2026, 12, 11, 23, 0)
        now = datetime.datetime(2026, 12, 12, 5, 0)   # after 4 AM cutoff
        self.assertTrue(is_new_day(last, CUTOFF, now=lambda: now))


class TestFormatDuration(unittest.TestCase):
    def test_hours_and_minutes(self):
        self.assertEqual(format_duration(11400), "3h 10m")

    def test_just_minutes(self):
        self.assertEqual(format_duration(2700), "45m")

    def test_zero(self):
        self.assertEqual(format_duration(0), "0m")

    def test_negative_clamped_to_zero(self):
        self.assertEqual(format_duration(-100), "0m")

    def test_one_hour_exactly(self):
        self.assertEqual(format_duration(3600), "1h 00m")

    def test_hms_format(self):
        self.assertEqual(format_duration_hms(3665), "1h 01m 05s")

    def test_hms_minutes_only(self):
        self.assertEqual(format_duration_hms(125), "2m 05s")

    def test_hms_seconds_only(self):
        self.assertEqual(format_duration_hms(45), "45s")


if __name__ == "__main__":
    unittest.main()
