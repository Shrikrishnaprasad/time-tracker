"""
day.py – Pure logical-date logic.

A "day" starts with the first active tick after the cutoff hour (default 4 AM).
Work past midnight, shutdowns and restarts all stay on the same logical date.

All functions accept an optional ``now`` callable so tests can inject a fake
clock without monkeypatching datetime.
"""
from __future__ import annotations

import datetime
from typing import Callable

_ClockFn = Callable[[], datetime.datetime]


def _now_utc() -> datetime.datetime:   # pragma: no cover
    return datetime.datetime.now()


def logical_date(
    cutoff_hour: int = 4,
    now: _ClockFn = _now_utc,
) -> datetime.date:
    """Return the logical working date for the current instant.

    ``(current_time - cutoff_hour hours).date()``

    Example: 2026-12-12 02:30 AM with cutoff=4 → returns 2026-12-11.
    """
    t = now()
    shifted = t - datetime.timedelta(hours=cutoff_hour)
    return shifted.date()


def logical_date_for(
    dt: datetime.datetime,
    cutoff_hour: int = 4,
) -> datetime.date:
    """Deterministic version that takes an explicit datetime."""
    return (dt - datetime.timedelta(hours=cutoff_hour)).date()


def format_date(d: datetime.date) -> str:
    return d.isoformat()          # "YYYY-MM-DD"


def parse_date(s: str) -> datetime.date:
    return datetime.date.fromisoformat(s)


def is_new_day(
    last_active: datetime.datetime,
    cutoff_hour: int = 4,
    now: _ClockFn = _now_utc,
) -> bool:
    """True if the logical date has advanced since ``last_active``."""
    return logical_date_for(now(), cutoff_hour) > logical_date_for(
        last_active, cutoff_hour
    )


def format_duration(seconds: int) -> str:
    """'3h 10m', '45m', '0m'."""
    h, rem = divmod(max(0, int(seconds)), 3600)
    m = rem // 60
    if h:
        return f"{h}h {m:02d}m"
    return f"{m}m"


def format_duration_hms(seconds: int) -> str:
    """'3h 10m 05s' – used in CLI."""
    h, rem = divmod(max(0, int(seconds)), 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m {s:02d}s"
    if m:
        return f"{m}m {s:02d}s"
    return f"{s}s"
