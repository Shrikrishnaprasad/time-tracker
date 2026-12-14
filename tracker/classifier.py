"""
classifier.py – Pure tick classifier.

Takes a snapshot of the system state and returns a TickResult describing
whether the tick is active or idle, and which app gets the credit.

No Windows API calls here; all inputs are injected so this module is fully
unit-testable on any platform.
"""
from __future__ import annotations

import dataclasses
import datetime
from typing import Optional

# Unproductive / away category keys (stored / shown in summaries)
IDLE_REASON_IDLE = "Idle"
IDLE_REASON_LOCKED = "Locked"   # transient — held until user categorizes
IDLE_REASON_SLEEP = "Sleep"     # transient — held until user categorizes
IDLE_REASON_BREAK = "Break"
IDLE_REASON_LUNCH = "Lunch"
MEETING_APP = "Meeting"


@dataclasses.dataclass(frozen=True)
class SystemSnapshot:
    """Everything the classifier needs for one tick."""

    # Seconds since last keyboard/mouse input (from GetLastInputInfo)
    idle_seconds: float

    # Lower-case exe filename of the foreground window process, e.g. "chrome.exe"
    # None if it cannot be determined (locked screen, etc.)
    foreground_exe: Optional[str]

    # Friendly app name resolved from the exe (e.g. "Google Chrome")
    foreground_app: Optional[str]

    # True if the screen is currently locked
    screen_locked: bool

    # True if Teams is currently the foreground window
    teams_foreground: bool

    # True if Teams is currently using the microphone (in a call/meeting)
    teams_mic_active: bool

    # Wall-clock time of this snapshot (used for gap detection)
    timestamp: datetime.datetime


@dataclasses.dataclass(frozen=True)
class TickResult:
    active: bool
    # The app key (friendly name or "Other") that gets credit; None if idle
    app_key: Optional[str]
    # Unproductive category when not active: Idle / Locked / Sleep
    idle_reason: Optional[str] = None
    # Seconds to attribute for this tick (poll interval, or full gap for Sleep)
    seconds: Optional[int] = None


OTHER_APP = "Other"


def classify(
    snap: SystemSnapshot,
    prev_timestamp: Optional[datetime.datetime],
    idle_threshold_seconds: float,
    poll_interval_seconds: float,
    ignored_exes_lower: frozenset[str],
) -> TickResult:
    """Classify one tick.

    Returns a TickResult. If active is False, app_key is None and idle_reason
    names the unproductive category. Sleep gaps count the full gap duration;
    other idle ticks count one poll interval.
    """
    poll = int(poll_interval_seconds)

    # --- Sleep/hibernate gap detection -----------------------------------
    if prev_timestamp is not None:
        gap = (snap.timestamp - prev_timestamp).total_seconds()
        if gap > 3 * poll_interval_seconds:
            # System was asleep or suspended — credit the whole gap as Sleep
            return TickResult(
                active=False,
                app_key=None,
                idle_reason=IDLE_REASON_SLEEP,
                seconds=max(poll, int(gap)),
            )

    # --- Determine active/idle ------------------------------------------
    teams_active = snap.teams_foreground or snap.teams_mic_active
    has_input = snap.idle_seconds <= idle_threshold_seconds

    if snap.screen_locked:
        # Locked screen: only active if Teams call is running
        if snap.teams_mic_active:
            return TickResult(
                active=True, app_key=_teams_key(), idle_reason=None, seconds=poll
            )
        return TickResult(
            active=False,
            app_key=None,
            idle_reason=IDLE_REASON_LOCKED,
            seconds=poll,
        )

    active = has_input or teams_active
    if not active:
        return TickResult(
            active=False,
            app_key=None,
            idle_reason=IDLE_REASON_IDLE,
            seconds=poll,
        )

    # --- App attribution (exactly one app per active tick) ---------------
    app_key = _attribute(snap, has_input, ignored_exes_lower)
    return TickResult(active=True, app_key=app_key, idle_reason=None, seconds=poll)


def _teams_key() -> str:
    return "Microsoft Teams"


def _attribute(
    snap: SystemSnapshot,
    has_input: bool,
    ignored_exes_lower: frozenset[str],
) -> str:
    """Decide which app gets credit for this active tick."""
    # Active call/meeting (mic in use) always counts as Teams, even if the
    # user is typing in another window during the call.
    if snap.teams_mic_active:
        return _teams_key()

    # Recent input → credit foreground app
    if has_input:
        exe = snap.foreground_exe or ""
        if exe.lower() in ignored_exes_lower:
            return OTHER_APP
        return snap.foreground_app or exe or OTHER_APP

    # No recent input but Teams is foreground (or always-active meeting app)
    return _teams_key()
