"""Unit tests for tracker.storage – uses a temp in-memory SQLite database."""
import datetime
import pathlib
import tempfile
import unittest

from tracker.storage import DayRecord, Storage


class TestStorage(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        db_path = pathlib.Path(self._tmpdir.name) / "test.db"
        self.db = Storage(db_path=db_path)

    def tearDown(self):
        self.db.close()
        self._tmpdir.cleanup()

    # ------------------------------------------------------------------
    def test_load_today_new_returns_empty_record(self):
        d = datetime.date(2026, 12, 11)
        record = self.db.load_today(d)
        self.assertEqual(record.date, d)
        self.assertEqual(record.total_active_seconds, 0)
        self.assertFalse(record.alert_fired)
        self.assertIsNone(record.start_time)

    def test_flush_and_reload(self):
        d = datetime.date(2026, 12, 11)
        record = DayRecord(
            date=d,
            start_time="09:00 AM",
            total_active_seconds=3600,
            idle_seconds=600,
            break_seconds=300,
            lunch_seconds=1200,
            alert_fired=False,
        )
        apps = {"Google Chrome": 1800, "Visual Studio Code": 900, "Other": 300}
        self.db.flush(record, apps)

        loaded = self.db.load_today(d)
        self.assertEqual(loaded.total_active_seconds, 3600)
        self.assertEqual(loaded.start_time, "09:00 AM")
        self.assertFalse(loaded.alert_fired)
        self.assertEqual(loaded.idle_seconds, 600)
        self.assertEqual(loaded.break_seconds, 300)
        self.assertEqual(loaded.lunch_seconds, 1200)
        self.assertEqual(loaded.total_unproductive_seconds, 2100)

        loaded_apps = self.db.load_app_usage(d)
        self.assertEqual(loaded_apps["Google Chrome"], 1800)
        self.assertEqual(loaded_apps["Visual Studio Code"], 900)

    def test_unproductive_breakdown(self):
        d = datetime.date(2026, 12, 11)
        record = DayRecord(date=d, idle_seconds=100, break_seconds=50, lunch_seconds=0)
        self.assertEqual(record.unproductive_breakdown(), {"Idle": 100, "Break": 50})

    def test_flush_updates_on_conflict(self):
        d = datetime.date(2026, 12, 11)
        record = DayRecord(date=d, total_active_seconds=1000)
        self.db.flush(record, {"Chrome": 500})

        record.total_active_seconds = 2000
        self.db.flush(record, {"Chrome": 1000, "VS Code": 1000})

        loaded = self.db.load_today(d)
        self.assertEqual(loaded.total_active_seconds, 2000)
        apps = self.db.load_app_usage(d)
        self.assertEqual(apps["Chrome"], 1000)
        self.assertEqual(apps["VS Code"], 1000)

    def test_alert_fired_persists(self):
        d = datetime.date(2026, 12, 11)
        record = DayRecord(date=d, total_active_seconds=28800, alert_fired=True)
        self.db.flush(record, {})

        loaded = self.db.load_today(d)
        self.assertTrue(loaded.alert_fired)

    def test_mid_day_restart_continues_count(self):
        """Simulate: tracker runs → flushes 5000s → restarts → loads 5000s."""
        d = datetime.date(2026, 12, 11)
        record = DayRecord(
            date=d,
            start_time="08:30 AM",
            total_active_seconds=5000,
        )
        self.db.flush(record, {"Chrome": 3000, "VS Code": 2000})

        # Simulate restart: new Storage instance on same DB
        restarted = Storage(db_path=self.db._path)
        loaded = restarted.load_today(d)
        self.assertEqual(loaded.total_active_seconds, 5000)
        self.assertEqual(loaded.start_time, "08:30 AM")
        apps = restarted.load_app_usage(d)
        self.assertEqual(apps["Chrome"], 3000)
        restarted.close()

    def test_csv_export(self):
        import csv
        import io

        d = datetime.date(2026, 12, 11)
        record = DayRecord(date=d, total_active_seconds=7200, start_time="09:00 AM")
        self.db.flush(record, {"Chrome": 3600, "VS Code": 3600})

        import pathlib
        out = pathlib.Path(self._tmpdir.name) / "export.csv"
        self.db.export_csv(out)
        self.assertTrue(out.exists())

        with open(out, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            rows = list(reader)
        self.assertEqual(len(rows), 2)
        apps_in_csv = {row["App"] for row in rows}
        self.assertIn("Chrome", apps_in_csv)

    def test_retention_cleanup(self):
        old_date = datetime.date(2026, 1, 1)
        new_date = datetime.date(2026, 12, 11)
        self.db.flush(DayRecord(date=old_date, total_active_seconds=1), {"A": 1})
        self.db.flush(DayRecord(date=new_date, total_active_seconds=1), {"B": 1})

        self.db.cleanup_old_data(retention_months=1)

        old_loaded = self.db.load_today(old_date)
        self.assertEqual(old_loaded.total_active_seconds, 0)  # wiped

        new_loaded = self.db.load_today(new_date)
        self.assertEqual(new_loaded.total_active_seconds, 1)  # kept

    def test_zero_retention_keeps_everything(self):
        d = datetime.date(2020, 1, 1)
        self.db.flush(DayRecord(date=d, total_active_seconds=999), {})
        self.db.cleanup_old_data(retention_months=0)
        loaded = self.db.load_today(d)
        self.assertEqual(loaded.total_active_seconds, 999)


if __name__ == "__main__":
    unittest.main()
