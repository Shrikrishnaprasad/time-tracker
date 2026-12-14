"""Tests for day summary payload and history listing helpers."""
from __future__ import annotations

import datetime
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tracker import config as config_mod
from tracker import notifier, storage
from tracker.local_api import _day_payload, _days_payload


class TestBuildDaySummary(unittest.TestCase):
    def test_basic_fields(self):
        payload = notifier.build_day_summary(
            date_label="2026-12-14",
            total_seconds=3660,
            start_time="09:00 AM",
            app_counts={"Chrome": 3600, "Other": 60},
            target_hours=8,
            unproductive={"Idle": 120},
            is_today=True,
        )
        self.assertEqual(payload["date"], "2026-12-14")
        self.assertTrue(payload["is_today"])
        self.assertEqual(payload["start_time"], "09:00 AM")
        self.assertIn("1h", payload["total_active"])
        self.assertEqual(payload["progress_pct"], 12)  # 3660/28800
        self.assertFalse(payload["goal_reached"])
        self.assertIn("Chrome", payload["apps_html"])
        self.assertIn("Idle", payload["unprod_html"])

    def test_goal_reached(self):
        payload = notifier.build_day_summary(
            date_label="2026-12-14",
            total_seconds=8 * 3600,
            start_time="09:00 AM",
            app_counts={"Code": 8 * 3600},
            target_hours=8,
            is_today=False,
        )
        self.assertTrue(payload["goal_reached"])
        self.assertEqual(payload["target_left"], "Done!")
        self.assertEqual(payload["log_off_time"], "Done!")
        self.assertEqual(payload["progress_pct"], 100)

    def test_log_off_today(self):
        payload = notifier.build_day_summary(
            date_label="2026-12-14",
            total_seconds=3600,
            start_time="09:00 AM",
            app_counts={"Chrome": 3600},
            target_hours=8,
            is_today=True,
        )
        self.assertEqual(payload["remaining_seconds"], 7 * 3600)
        self.assertNotEqual(payload["log_off_time"], "—")
        self.assertRegex(payload["log_off_time"], r"\d{1,2}:\d{2} (AM|PM)")

    def test_log_off_past_day_hidden(self):
        payload = notifier.build_day_summary(
            date_label="2026-12-11",
            total_seconds=3600,
            start_time="09:00 AM",
            app_counts={"Chrome": 3600},
            target_hours=8,
            is_today=False,
        )
        self.assertEqual(payload["log_off_time"], "—")


class TestHistoryApiHelpers(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmpdir.name) / "t.db"
        self.db = storage.Storage(self.db_path)
        config_mod.cfg = {**config_mod.DEFAULTS}

    def tearDown(self):
        self.db.close()
        self._tmpdir.cleanup()

    def test_days_and_day_payload(self):
        d1 = datetime.date(2026, 12, 10)
        d2 = datetime.date(2026, 12, 11)
        rec1 = storage.DayRecord(date=d1, start_time="09:00 AM", total_active_seconds=3600)
        rec2 = storage.DayRecord(date=d2, start_time="10:00 AM", total_active_seconds=7200)
        self.db.flush(rec1, {"Chrome": 3600})
        self.db.flush(rec2, {"Code": 7200})

        real_storage = storage.Storage

        def _make_db(*_a, **_k):
            return real_storage(self.db_path)

        with mock.patch("tracker.storage.Storage", _make_db), mock.patch(
            "tracker.day.logical_date", return_value=d2
        ):
            listing = _days_payload()
            self.assertEqual(listing["today"], "2026-12-11")
            self.assertIn("2026-12-10", listing["dates"])
            self.assertIn("2026-12-11", listing["dates"])

            day1 = _day_payload("2026-12-10")
            self.assertEqual(day1["date"], "2026-12-10")
            self.assertFalse(day1["is_today"])
            self.assertIn("Chrome", day1["apps_html"])

            day2 = _day_payload("2026-12-11")
            self.assertTrue(day2["is_today"])
            self.assertIn("Code", day2["apps_html"])

    def test_invalid_date(self):
        with self.assertRaises(ValueError):
            _day_payload("not-a-date")


if __name__ == "__main__":
    unittest.main()
