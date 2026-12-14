"""
main.py – Background tracker main loop.

Responsibilities:
  - Single-instance guard via a named Win32 mutex.
  - 10-second poll loop: snapshot → classify → accumulate in-memory counters.
  - 60-second periodic flush to SQLite.
  - Flush on day rollover, lock/sleep detection, shutdown.
  - Fire 8h alert (once) and optional hourly reminders.
  - Rotating log file.

Run with:  pythonw -m tracker
"""
from __future__ import annotations

import atexit
import ctypes
import ctypes.wintypes
import datetime
import logging
import logging.handlers
import os
import pathlib
import signal
import sys
import time
from typing import Dict, Optional

# ---------------------------------------------------------------------------
# Bootstrap: load config and set up logging BEFORE importing other modules
# that might call config.cfg at import time.
# ---------------------------------------------------------------------------
from tracker.config import DATA_DIR, load as load_config

cfg = load_config()

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------
LOG_PATH = DATA_DIR / "tracker.log"


def _setup_logging() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(logging.INFO)

    # Rotating file: 500 KB × 3 backups
    fh = logging.handlers.RotatingFileHandler(
        LOG_PATH, maxBytes=500_000, backupCount=3, encoding="utf-8"
    )
    fh.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)-8s %(name)s: %(message)s")
    )
    root.addHandler(fh)


_setup_logging()
logger = logging.getLogger(__name__)

# Now safe to import the rest of the tracker modules.
from tracker import appnames, away_prompt, classifier, day, local_api, notifier, storage, teams, win_api
from tracker.classifier import SystemSnapshot, TickResult

# ---------------------------------------------------------------------------
# Single-instance mutex
# ---------------------------------------------------------------------------
MUTEX_NAME = "Global\\ProductivityTracker_SingleInstance"
_mutex_handle: Optional[int] = None


def _acquire_mutex() -> bool:
    """Create a named mutex. Returns False if another instance is running."""
    global _mutex_handle
    h = ctypes.windll.kernel32.CreateMutexW(None, True, MUTEX_NAME)
    if not h:
        return False
    err = ctypes.windll.kernel32.GetLastError()
    if err == 183:  # ERROR_ALREADY_EXISTS
        ctypes.windll.kernel32.CloseHandle(h)
        return False
    _mutex_handle = h
    return True


def _release_mutex() -> None:
    global _mutex_handle
    if _mutex_handle:
        ctypes.windll.kernel32.ReleaseMutex(_mutex_handle)
        ctypes.windll.kernel32.CloseHandle(_mutex_handle)
        _mutex_handle = None


# ---------------------------------------------------------------------------
# Main loop state
# ---------------------------------------------------------------------------
class TrackerState:
    def __init__(self) -> None:
        self.db = storage.Storage()
        self.today: datetime.date = day.logical_date(cfg["day_cutoff_hour"])
        self.record: storage.DayRecord = self.db.load_today(self.today)
        self.app_counts: Dict[str, int] = self.db.load_app_usage(self.today)

        # In-memory accumulators (seconds since last flush merged back in)
        self._base_total = self.record.total_active_seconds
        self._tick_total = 0  # accumulated since last flush
        self._tick_apps: Dict[str, int] = {}  # since last flush
        self._tick_idle = 0
        self._tick_break = 0
        self._tick_lunch = 0
        self._tick_locked = 0  # legacy only
        self._tick_sleep = 0   # legacy only

        # Lock/sleep/idle away buffer — attributed after Break/Lunch/Meeting prompt
        self._away_buffer = 0
        self._in_away = False
        # True if any tick in this away stretch was lock/sleep (vs unlocked Idle)
        self._away_from_lock = False

        # Teams call/meeting session tracking (for log + duration)
        self._in_call = False
        self._call_started: Optional[datetime.datetime] = None
        self._call_seconds = 0

        self.prev_snapshot_time: Optional[datetime.datetime] = None
        self.last_flush_time: float = time.monotonic()
        # Last milestone hour that was notified (e.g. 4 means "4h" already
        # fired). Snapped to notify_every_hours so a restart never re-fires.
        _every = max(1, int(cfg.get("notify_every_hours", 2)))
        _hours = self.record.total_active_seconds // 3600
        self.last_notified_hour: int = (_hours // _every) * _every

        logger.info(
            "Loaded today=%s start=%s total=%ds unproductive=%ds alert_fired=%s",
            day.format_date(self.today),
            self.record.start_time,
            self.record.total_active_seconds,
            self.record.total_unproductive_seconds,
            self.record.alert_fired,
        )

    @property
    def total_active_seconds(self) -> int:
        return self._base_total + self._tick_total

    def live_unproductive(self) -> Dict[str, int]:
        """Current unproductive totals including unflushed ticks."""
        return {
            "Idle": self.record.idle_seconds + self._tick_idle,
            "Break": self.record.break_seconds + self._tick_break,
            "Lunch": self.record.lunch_seconds + self._tick_lunch,
            "Locked": self.record.locked_seconds + self._tick_locked,
            "Sleep": self.record.sleep_seconds + self._tick_sleep,
        }

    def accumulate(self, app_key: str, seconds: int) -> None:
        self._tick_total += seconds
        self._tick_apps[app_key] = self._tick_apps.get(app_key, 0) + seconds

    def accumulate_unproductive(self, reason: str, seconds: int) -> None:
        if seconds <= 0:
            return
        if reason == classifier.IDLE_REASON_IDLE:
            self._tick_idle += seconds
        elif reason == classifier.IDLE_REASON_BREAK:
            self._tick_break += seconds
        elif reason == classifier.IDLE_REASON_LUNCH:
            self._tick_lunch += seconds
        elif reason == classifier.IDLE_REASON_LOCKED:
            self._tick_locked += seconds
        elif reason == classifier.IDLE_REASON_SLEEP:
            self._tick_sleep += seconds

    def resolve_away(
        self,
        seconds: int,
        min_prompt_seconds: int,
        *,
        from_lock: bool = True,
    ) -> None:
        """Attribute buffered away time via Break/Lunch/Meeting/Idle prompt.

        ``from_lock`` True (lock/sleep): under-threshold → Break.
        ``from_lock`` False (unlocked Idle): under-threshold → Idle;
        only prompts when ``seconds >= min_prompt_seconds``.
        """
        if seconds <= 0:
            return
        if seconds < min_prompt_seconds:
            if from_lock:
                logger.info(
                    "Away %ds under prompt threshold (%ds); auto Break",
                    seconds,
                    min_prompt_seconds,
                )
                self.accumulate_unproductive(classifier.IDLE_REASON_BREAK, seconds)
            else:
                logger.info(
                    "Idle away %ds under prompt threshold (%ds); keep as Idle",
                    seconds,
                    min_prompt_seconds,
                )
                self.accumulate_unproductive(classifier.IDLE_REASON_IDLE, seconds)
            return

        choice = away_prompt.ask_away_reason(seconds)

        if choice == away_prompt.CHOICE_MEETING:
            self.set_start_time_if_needed()
            self.accumulate(classifier.MEETING_APP, seconds)
        elif choice == away_prompt.CHOICE_LUNCH:
            self.accumulate_unproductive(classifier.IDLE_REASON_LUNCH, seconds)
        elif choice == away_prompt.CHOICE_IDLE:
            self.accumulate_unproductive(classifier.IDLE_REASON_IDLE, seconds)
        else:
            self.accumulate_unproductive(classifier.IDLE_REASON_BREAK, seconds)

    def set_start_time_if_needed(self) -> None:
        if self.record.start_time is None:
            self.record.start_time = datetime.datetime.now().strftime("%I:%M %p")

    def flush(self) -> None:
        """Merge tick buffers into record + app_counts and write to disk."""
        # Merge tick buffers
        self.record.total_active_seconds = self.total_active_seconds
        self.record.idle_seconds += self._tick_idle
        self.record.break_seconds += self._tick_break
        self.record.lunch_seconds += self._tick_lunch
        self.record.locked_seconds += self._tick_locked
        self.record.sleep_seconds += self._tick_sleep
        for app, secs in self._tick_apps.items():
            self.app_counts[app] = self.app_counts.get(app, 0) + secs

        # Reset tick buffers
        self._base_total = self.record.total_active_seconds
        self._tick_total = 0
        self._tick_apps = {}
        self._tick_idle = 0
        self._tick_break = 0
        self._tick_lunch = 0
        self._tick_locked = 0
        self._tick_sleep = 0

        self.db.flush(self.record, self.app_counts)
        self.last_flush_time = time.monotonic()

    def rollover(self) -> None:
        """Flush current day and start a fresh one."""
        logger.info("Day rollover: %s → %s", self.today, day.logical_date(cfg["day_cutoff_hour"]))
        # Attribute any pending away to Break/Idle so it isn't lost across midnight
        if self._away_buffer > 0:
            self.resolve_away(
                self._away_buffer,
                min_prompt_seconds=10**9,
                from_lock=self._away_from_lock,
            )
            self._away_buffer = 0
            self._in_away = False
            self._away_from_lock = False
        self.flush()
        self.today = day.logical_date(cfg["day_cutoff_hour"])
        self.record = self.db.load_today(self.today)
        self.app_counts = self.db.load_app_usage(self.today)
        self._base_total = self.record.total_active_seconds
        self._tick_total = 0
        self._tick_apps = {}
        self._tick_idle = 0
        self._tick_break = 0
        self._tick_lunch = 0
        self._tick_locked = 0
        self._tick_sleep = 0
        self._away_buffer = 0
        self._in_away = False
        self._away_from_lock = False
        self._in_call = False
        self._call_started = None
        self._call_seconds = 0
        self.last_notified_hour = 0


# ---------------------------------------------------------------------------
# Ignored exe set (built once from config)
# ---------------------------------------------------------------------------
def _ignored_set() -> frozenset[str]:
    return frozenset(cfg.get("ignored_processes_lower", []))


def _always_active_set() -> frozenset[str]:
    return frozenset(cfg.get("always_active_exes_lower", cfg.get("always_active_apps_lower", [])))


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------
def run() -> None:
    if not _acquire_mutex():
        logger.warning("Another tracker instance is running; exiting.")
        sys.exit(0)

    logger.info("Productivity Tracker started (PID=%d)", os.getpid())

    state = TrackerState()

    # Localhost settings API for summary.html (file:// → CORS fetch)
    local_api.start(cfg.get("local_api_port", 18765))

    # Cleanup old data on startup
    state.db.cleanup_old_data(cfg.get("retention_months", 0))

    ignored = _ignored_set()
    always_active = _always_active_set()
    poll = cfg["poll_interval_seconds"]
    idle_threshold = cfg["idle_threshold_minutes"] * 60.0
    target_secs = cfg["target_hours"] * 3600
    top_n = cfg["top_apps_in_toast"]
    min_secs = cfg["min_app_seconds_in_list"]

    def _flush_and_exit() -> None:
        logger.info("Shutdown: flushing and exiting.")
        try:
            # Attribute pending away without popup on shutdown
            if state._away_buffer > 0:
                state.resolve_away(
                    state._away_buffer,
                    min_prompt_seconds=10**9,
                    from_lock=state._away_from_lock,
                )
                state._away_buffer = 0
                state._in_away = False
                state._away_from_lock = False
            if state._in_call:
                logger.info(
                    "Call/meeting ended (shutdown) — duration %s (%ds)",
                    day.format_duration(state._call_seconds),
                    state._call_seconds,
                )
                state._in_call = False
            state.flush()
        except Exception:
            pass
        _release_mutex()

    atexit.register(_flush_and_exit)

    # Windows console control handler (for CTRL_SHUTDOWN_EVENT etc.)
    try:
        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.DWORD)
        def _ctrl_handler(ctrl_type):
            state.flush()
            return False  # let Windows terminate us

        ctypes.windll.kernel32.SetConsoleCtrlHandler(_ctrl_handler, True)
    except Exception as exc:
        logger.debug("SetConsoleCtrlHandler failed: %s", exc)

    while True:
        try:
            _tick(state, ignored, always_active, poll, idle_threshold,
                  target_secs, top_n, min_secs)
        except Exception as exc:
            logger.exception("Unhandled exception in tick: %s", exc)

        time.sleep(poll)


def _track_call_session(
    state: TrackerState,
    mic_active: bool,
    now: datetime.datetime,
    poll: int,
) -> None:
    """Log Teams call/meeting start and end with duration."""
    if mic_active and not state._in_call:
        state._in_call = True
        state._call_started = now
        state._call_seconds = 0
        logger.info("Call/meeting started (Teams mic active)")
    elif mic_active and state._in_call:
        state._call_seconds += poll
    elif not mic_active and state._in_call:
        duration = state._call_seconds
        if state._call_started is not None:
            # Prefer wall-clock span when available (covers sleep gaps)
            duration = max(duration, int((now - state._call_started).total_seconds()))
        logger.info(
            "Call/meeting ended — duration %s (%ds)",
            day.format_duration(duration),
            duration,
        )
        state._in_call = False
        state._call_started = None
        state._call_seconds = 0


def _tick(
    state: TrackerState,
    ignored: frozenset[str],
    always_active: frozenset[str],
    poll: int,
    idle_threshold: float,
    target_secs: int,
    top_n: int,
    min_secs: int,
) -> None:
    now = datetime.datetime.now()

    # --- Day rollover ---
    new_day = day.logical_date(cfg["day_cutoff_hour"])
    if new_day != state.today:
        state.rollover()

    # --- Windows snapshot ---
    idle_secs = win_api.idle_seconds()
    # Soft lock: no foreground hwnd while already past idle threshold is
    # typical for Win+L when OpenInputDesktop still reports "Default".
    locked = win_api.is_screen_locked(
        assume_locked_if_no_foreground=(idle_secs > idle_threshold)
    )
    pid, exe_path = win_api.foreground_info()
    exe_name = os.path.basename(exe_path).lower() if exe_path else ""

    t_fg, t_mic = teams.snapshot_teams(always_active)
    _track_call_session(state, t_mic, now, poll)

    friendly = appnames.resolve(
        exe_path,
        cfg.get("app_name_overrides", {}),
        ignored,
    )

    snap = SystemSnapshot(
        idle_seconds=idle_secs,
        foreground_exe=exe_name,
        foreground_app=friendly,
        screen_locked=locked,
        teams_foreground=t_fg,
        teams_mic_active=t_mic,
        timestamp=now,
    )

    # --- Classify ---
    result: TickResult = classifier.classify(
        snap=snap,
        prev_timestamp=state.prev_snapshot_time,
        idle_threshold_seconds=idle_threshold,
        poll_interval_seconds=poll,
        ignored_exes_lower=ignored,
    )
    state.prev_snapshot_time = now

    secs = result.seconds if result.seconds is not None else poll
    min_away = int(cfg.get("away_prompt_min_seconds", 60))
    idle_away_min = int(cfg.get("idle_away_prompt_min_seconds", 60))

    if result.idle_reason == classifier.IDLE_REASON_SLEEP:
        # Wake from sleep/hibernate: fold any lock/idle buffer into one prompt
        away_secs = state._away_buffer + secs
        from_lock = True  # sleep always counts as lock-style away
        state._away_buffer = 0
        state._in_away = False
        state._away_from_lock = False
        state.resolve_away(away_secs, min_away, from_lock=from_lock)
    elif result.idle_reason == classifier.IDLE_REASON_LOCKED:
        # Hold locked time until unlock, then prompt
        state._away_buffer += secs
        state._in_away = True
        state._away_from_lock = True
    elif result.idle_reason == classifier.IDLE_REASON_IDLE:
        # Hold unlocked idle until activity returns; long stretches prompt
        state._away_buffer += secs
        state._in_away = True
        # leave _away_from_lock as-is (True if lock mixed into this stretch)
    else:
        # Active again → resolve any buffered away, then credit the app
        if state._in_away and state._away_buffer > 0:
            threshold = min_away if state._away_from_lock else idle_away_min
            state.resolve_away(
                state._away_buffer,
                threshold,
                from_lock=state._away_from_lock,
            )
            state._away_buffer = 0
            state._in_away = False
            state._away_from_lock = False

        if result.active and result.app_key:
            state.set_start_time_if_needed()
            state.accumulate(result.app_key, secs)

    # --- Periodic flush (every 60s) ---
    if time.monotonic() - state.last_flush_time >= 60:
        state.flush()

    # --- Milestone notifications (every N hours of active time) ---
    total = state.total_active_seconds
    completed_hours = total // 3600
    every = max(1, int(cfg.get("notify_every_hours", 2)))
    milestone = (completed_hours // every) * every
    if milestone >= every and milestone > state.last_notified_hour:
        state.last_notified_hour = milestone
        is_target = (milestone * 3600 >= target_secs)
        # Mark alert_fired at the daily target
        if is_target and not state.record.alert_fired:
            state.record.alert_fired = True
        state.flush()
        logger.info(
            "Hour milestone %dh (total=%ds); firing notification.", milestone, total
        )
        notifier.notify_milestone(
            completed_hours=milestone,
            total_seconds=total,
            start_time=state.record.start_time,
            app_counts={**state.app_counts, **state._tick_apps},
            unproductive=state.live_unproductive(),
            target_hours=cfg["target_hours"],
            top_n=top_n,
            min_seconds=min_secs,
            notify_every_hours=int(cfg.get("notify_every_hours", 2)),
            local_api_port=int(cfg.get("local_api_port", 18765)),
        )
