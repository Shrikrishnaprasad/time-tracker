"""
cli.py – Command-line interface for the Productivity Tracker.

Usage
-----
  python -m tracker                 # start background tracker (no args)
  python -m tracker --today         # print today's summary to stdout
  python -m tracker --view          # open today's summary in the browser
  python -m tracker --export        # export full history to CSV
  python -m tracker --status        # check if tracker is running
  python -m tracker --test-alert    # preview the 8h toast without waiting
"""
from __future__ import annotations

import argparse
import datetime
import os
import pathlib
import sys
import webbrowser

# ---------------------------------------------------------------------------
# Lazy import helpers so CLI commands that don't need Windows APIs work on
# any platform (useful for the pure-logic unit tests).
# ---------------------------------------------------------------------------


def _load_cfg():
    from tracker.config import load
    return load()


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(
        prog="tracker",
        description="Productivity Time Tracker",
    )
    parser.add_argument("--today", action="store_true", help="Print today's summary")
    parser.add_argument(
        "--view",
        action="store_true",
        help="Open today's summary in the default browser",
    )
    parser.add_argument(
        "--export",
        metavar="PATH",
        nargs="?",
        const="",
        help="Export history to CSV (optional path; default: tracker_export.csv in DATA_DIR)",
    )
    parser.add_argument("--status", action="store_true", help="Check if tracker is running")
    parser.add_argument(
        "--test-alert",
        action="store_true",
        dest="test_alert",
        help="Fire a test toast notification with current totals",
    )

    args = parser.parse_args(argv)

    # No flags → start the tracker
    if not any(
        [args.today, args.view, args.export is not None, args.status, args.test_alert]
    ):
        from tracker.main import run
        run()
        return

    cfg = _load_cfg()

    if args.today:
        _cmd_today(cfg)

    if args.view:
        _cmd_view(cfg)

    if args.export is not None:
        _cmd_export(cfg, args.export)

    if args.status:
        _cmd_status()

    if args.test_alert:
        _cmd_test_alert(cfg)


# ---------------------------------------------------------------------------
# --today
# ---------------------------------------------------------------------------
def _cmd_today(cfg) -> None:
    from tracker import day, storage
    from tracker.day import format_duration_hms

    db = storage.Storage()
    today = day.logical_date(cfg["day_cutoff_hour"])
    record = db.load_today(today)
    app_counts = db.load_app_usage(today)

    target = cfg["target_hours"] * 3600
    total = record.total_active_seconds
    remaining = max(0, target - total)

    unprod = record.total_unproductive_seconds
    print(f"\nProductivity Tracker — {day.format_date(today)}")
    print(f"  Started       : {record.start_time or 'not yet'}")
    print(f"  Active total  : {format_duration_hms(total)}")
    print(f"  Target left   : {format_duration_hms(remaining)}")
    print(f"  Alert fired   : {'yes' if record.alert_fired else 'no'}")

    if app_counts:
        print("\n  Per-app breakdown:")
        ranked = sorted(app_counts.items(), key=lambda x: -x[1])
        for app, secs in ranked:
            if secs < cfg.get("min_app_seconds_in_list", 60):
                continue
            bar_len = max(1, int(secs / max(total, 1) * 30))
            bar = "█" * bar_len
            print(f"    {bar:<30s}  {app:<30s}  {format_duration_hms(secs)}")
    else:
        print("\n  No app data recorded today yet.")

    breakdown = record.unproductive_breakdown()
    print(f"\n  Unproductive  : {format_duration_hms(unprod)}")
    if breakdown:
        for label, secs in sorted(breakdown.items(), key=lambda x: -x[1]):
            bar_len = max(1, int(secs / max(unprod, 1) * 30))
            bar = "░" * bar_len
            print(f"    {bar:<30s}  {label:<30s}  {format_duration_hms(secs)}")
    print()


# ---------------------------------------------------------------------------
# --view
# ---------------------------------------------------------------------------
def _cmd_view(cfg) -> None:
    from tracker import day, notifier, storage
    from tracker.config import DATA_DIR
    from tracker.day import format_duration_hms

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    db = storage.Storage()
    today = day.logical_date(cfg["day_cutoff_hour"])
    record = db.load_today(today)
    app_counts = db.load_app_usage(today)

    target = cfg["target_hours"] * 3600
    total = record.total_active_seconds
    remaining = max(0, target - total)

    notifier._write_summary_html(
        total_seconds=total,
        start_time=record.start_time,
        app_counts=app_counts,
        date_label=day.format_date(today),
        target_left=format_duration_hms(remaining),
        target_hours=cfg["target_hours"],
        unproductive={
            "Idle": record.idle_seconds,
            "Break": record.break_seconds,
            "Lunch": record.lunch_seconds,
            "Locked": record.locked_seconds,
            "Sleep": record.sleep_seconds,
        },
        notify_every_hours=int(cfg.get("notify_every_hours", 2)),
        local_api_port=int(cfg.get("local_api_port", 18765)),
    )

    url = notifier.SUMMARY_PATH.resolve().as_uri()
    webbrowser.open(url)


# ---------------------------------------------------------------------------
# --export
# ---------------------------------------------------------------------------
def _cmd_export(cfg, out_path: str) -> None:
    from tracker import storage
    from tracker.config import DATA_DIR

    db = storage.Storage()
    if not out_path:
        out = DATA_DIR / "tracker_export.csv"
    else:
        out = pathlib.Path(out_path)
    db.export_csv(out)
    print(f"Exported to: {out}")
    try:
        os.startfile(str(out))
    except Exception:
        pass


# ---------------------------------------------------------------------------
# --status
# ---------------------------------------------------------------------------
def _cmd_status() -> None:
    import ctypes

    MUTEX_NAME = "Global\\ProductivityTracker_SingleInstance"
    h = ctypes.windll.kernel32.OpenMutexW(0x00100000, False, MUTEX_NAME)  # SYNCHRONIZE
    if h:
        ctypes.windll.kernel32.CloseHandle(h)
        print("Tracker is RUNNING.")
    else:
        print("Tracker is NOT running.")


# ---------------------------------------------------------------------------
# --test-alert
# ---------------------------------------------------------------------------
def _cmd_test_alert(cfg) -> None:
    from tracker import day, notifier, storage

    db = storage.Storage()
    today = day.logical_date(cfg["day_cutoff_hour"])
    record = db.load_today(today)
    app_counts = db.load_app_usage(today)

    # If no real data, inject sample data for preview
    if not app_counts:
        app_counts = {
            "Google Chrome": 11400,
            "Visual Studio Code": 9600,
            "Microsoft Teams": 5400,
            "Microsoft Excel": 1500,
            "Other": 300,
        }
        total = sum(app_counts.values())
        start = "09:00 AM"
        unproductive = {"Idle": 900, "Break": 1800, "Lunch": 2700}
    else:
        total = record.total_active_seconds or sum(app_counts.values())
        start = record.start_time
        unproductive = {
            "Idle": record.idle_seconds,
            "Break": record.break_seconds,
            "Lunch": record.lunch_seconds,
            "Locked": record.locked_seconds,
            "Sleep": record.sleep_seconds,
        }

    print(f"Firing test alert (total={total}s) …")
    notifier.notify_8h(
        total_seconds=total,
        start_time=start,
        app_counts=app_counts,
        top_n=cfg["top_apps_in_toast"],
        min_seconds=cfg["min_app_seconds_in_list"],
        is_reminder=False,
        unproductive=unproductive,
        notify_every_hours=int(cfg.get("notify_every_hours", 2)),
        local_api_port=int(cfg.get("local_api_port", 18765)),
    )
    print("Done. Click the notification to open the summary page.")
