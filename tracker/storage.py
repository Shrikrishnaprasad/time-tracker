"""
storage.py – SQLite persistence layer (WAL mode).

Schema
------
days      – one row per logical date: start_time, total_active_seconds,
            unproductive (idle/break/lunch + legacy locked/sleep) seconds,
            alert_fired, last_updated.
app_usage – (date, app_name) → seconds accumulated.

Usage
-----
  db = Storage()
  record = db.load_today(logical_date)   # DayRecord (possibly new/empty)
  db.flush(record, app_counts)           # write in-memory state to disk
  db.export_csv(path)                    # all history as CSV
"""
from __future__ import annotations

import csv
import datetime
import logging
import pathlib
import sqlite3
from dataclasses import dataclass
from typing import Dict, Optional

from tracker.config import DATA_DIR
from tracker.day import format_date, parse_date

logger = logging.getLogger(__name__)

DB_PATH = DATA_DIR / "tracker.db"

_UNPROD_COLS = (
    "idle_seconds",
    "break_seconds",
    "lunch_seconds",
    "locked_seconds",
    "sleep_seconds",
)


# ---------------------------------------------------------------------------
# Data containers
# ---------------------------------------------------------------------------
@dataclass
class DayRecord:
    date: datetime.date
    start_time: Optional[str] = None      # "HH:MM" of first active tick
    total_active_seconds: int = 0
    idle_seconds: int = 0
    break_seconds: int = 0
    lunch_seconds: int = 0
    locked_seconds: int = 0   # legacy (pre away-prompt)
    sleep_seconds: int = 0    # legacy (pre away-prompt)
    alert_fired: bool = False
    last_updated: Optional[str] = None    # "HH:MM"

    @property
    def total_unproductive_seconds(self) -> int:
        return (
            self.idle_seconds
            + self.break_seconds
            + self.lunch_seconds
            + self.locked_seconds
            + self.sleep_seconds
        )

    def unproductive_breakdown(self) -> Dict[str, int]:
        """Return non-zero unproductive categories for display."""
        return {
            k: v
            for k, v in (
                ("Idle", self.idle_seconds),
                ("Break", self.break_seconds),
                ("Lunch", self.lunch_seconds),
                ("Locked", self.locked_seconds),
                ("Sleep", self.sleep_seconds),
            )
            if v > 0
        }


# ---------------------------------------------------------------------------
# Storage class
# ---------------------------------------------------------------------------
class Storage:
    def __init__(self, db_path: pathlib.Path = DB_PATH) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._path = db_path
        self._conn = self._connect()
        self._create_tables()

    # ------------------------------------------------------------------
    # Connection / schema
    # ------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._path), check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _create_tables(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS days (
                date                TEXT PRIMARY KEY,
                start_time          TEXT,
                total_active_seconds INTEGER NOT NULL DEFAULT 0,
                idle_seconds        INTEGER NOT NULL DEFAULT 0,
                break_seconds       INTEGER NOT NULL DEFAULT 0,
                lunch_seconds       INTEGER NOT NULL DEFAULT 0,
                locked_seconds      INTEGER NOT NULL DEFAULT 0,
                sleep_seconds       INTEGER NOT NULL DEFAULT 0,
                alert_fired         INTEGER NOT NULL DEFAULT 0,
                last_updated        TEXT
            );

            CREATE TABLE IF NOT EXISTS app_usage (
                date     TEXT NOT NULL,
                app_name TEXT NOT NULL,
                seconds  INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (date, app_name)
            );
            """
        )
        self._conn.commit()
        self._migrate_unproductive_columns()

    def _migrate_unproductive_columns(self) -> None:
        """Add unproductive columns to existing DBs created before this feature."""
        cur = self._conn.execute("PRAGMA table_info(days)")
        existing = {row[1] for row in cur.fetchall()}
        for col in _UNPROD_COLS:
            if col not in existing:
                self._conn.execute(
                    f"ALTER TABLE days ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0"
                )
                logger.info("Migrated days table: added %s", col)
        self._conn.commit()

    # ------------------------------------------------------------------
    # Load
    # ------------------------------------------------------------------
    def load_today(self, date: datetime.date) -> DayRecord:
        """Load an existing DayRecord for ``date``, or return a fresh one."""
        date_str = format_date(date)
        cur = self._conn.execute(
            "SELECT start_time, total_active_seconds, alert_fired, last_updated, "
            "idle_seconds, break_seconds, lunch_seconds, "
            "locked_seconds, sleep_seconds "
            "FROM days WHERE date = ?",
            (date_str,),
        )
        row = cur.fetchone()
        if row:
            return DayRecord(
                date=date,
                start_time=row[0],
                total_active_seconds=row[1],
                alert_fired=bool(row[2]),
                last_updated=row[3],
                idle_seconds=row[4] or 0,
                break_seconds=row[5] or 0,
                lunch_seconds=row[6] or 0,
                locked_seconds=row[7] or 0,
                sleep_seconds=row[8] or 0,
            )
        return DayRecord(date=date)

    def load_app_usage(self, date: datetime.date) -> Dict[str, int]:
        """Return {app_name: seconds} for ``date``."""
        date_str = format_date(date)
        cur = self._conn.execute(
            "SELECT app_name, seconds FROM app_usage WHERE date = ?",
            (date_str,),
        )
        return {row[0]: row[1] for row in cur.fetchall()}

    # ------------------------------------------------------------------
    # Flush (upsert)
    # ------------------------------------------------------------------
    def flush(
        self,
        record: DayRecord,
        app_counts: Dict[str, int],
    ) -> None:
        """Write in-memory state to SQLite atomically."""
        date_str = format_date(record.date)
        now_str = datetime.datetime.now().strftime("%H:%M")

        try:
            with self._conn:
                # Upsert the day row
                self._conn.execute(
                    """
                    INSERT INTO days
                        (date, start_time, total_active_seconds,
                         idle_seconds, break_seconds, lunch_seconds,
                         locked_seconds, sleep_seconds,
                         alert_fired, last_updated)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(date) DO UPDATE SET
                        start_time           = excluded.start_time,
                        total_active_seconds = excluded.total_active_seconds,
                        idle_seconds         = excluded.idle_seconds,
                        break_seconds        = excluded.break_seconds,
                        lunch_seconds        = excluded.lunch_seconds,
                        locked_seconds       = excluded.locked_seconds,
                        sleep_seconds        = excluded.sleep_seconds,
                        alert_fired          = excluded.alert_fired,
                        last_updated         = excluded.last_updated
                    """,
                    (
                        date_str,
                        record.start_time,
                        record.total_active_seconds,
                        record.idle_seconds,
                        record.break_seconds,
                        record.lunch_seconds,
                        record.locked_seconds,
                        record.sleep_seconds,
                        int(record.alert_fired),
                        now_str,
                    ),
                )
                # Upsert app_usage rows
                for app_name, seconds in app_counts.items():
                    if seconds <= 0:
                        continue
                    self._conn.execute(
                        """
                        INSERT INTO app_usage (date, app_name, seconds)
                        VALUES (?, ?, ?)
                        ON CONFLICT(date, app_name) DO UPDATE SET
                            seconds = excluded.seconds
                        """,
                        (date_str, app_name, seconds),
                    )
        except sqlite3.Error as exc:
            logger.error("Storage.flush failed: %s", exc)

    # ------------------------------------------------------------------
    # History / export
    # ------------------------------------------------------------------
    def all_dates(self) -> list[datetime.date]:
        cur = self._conn.execute("SELECT date FROM days ORDER BY date")
        return [parse_date(row[0]) for row in cur.fetchall()]

    def export_csv(self, out_path: pathlib.Path) -> None:
        """Write full history to a CSV file."""
        cur = self._conn.execute(
            """
            SELECT a.date, a.app_name, a.seconds,
                   d.total_active_seconds, d.start_time,
                   d.idle_seconds, d.break_seconds, d.lunch_seconds,
                   d.locked_seconds, d.sleep_seconds
            FROM app_usage a
            JOIN days d ON d.date = a.date
            ORDER BY a.date, a.seconds DESC
            """
        )
        rows = cur.fetchall()
        with open(out_path, "w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.writer(fh)
            writer.writerow(
                [
                    "Date",
                    "App",
                    "Seconds",
                    "Day Total Seconds",
                    "Start Time",
                    "Idle Seconds",
                    "Break Seconds",
                    "Lunch Seconds",
                    "Locked Seconds",
                    "Sleep Seconds",
                ]
            )
            writer.writerows(rows)
        logger.info("Exported CSV to %s (%d rows)", out_path, len(rows))

    # ------------------------------------------------------------------
    # Retention cleanup
    # ------------------------------------------------------------------
    def cleanup_old_data(self, retention_months: int) -> None:
        """Delete records older than ``retention_months``. 0 = keep forever."""
        if retention_months <= 0:
            return
        cutoff = datetime.date.today() - datetime.timedelta(days=retention_months * 30)
        cutoff_str = format_date(cutoff)
        with self._conn:
            self._conn.execute("DELETE FROM app_usage WHERE date < ?", (cutoff_str,))
            self._conn.execute("DELETE FROM days WHERE date < ?", (cutoff_str,))
        logger.info("Cleaned up data older than %s", cutoff_str)

    # ------------------------------------------------------------------
    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass
