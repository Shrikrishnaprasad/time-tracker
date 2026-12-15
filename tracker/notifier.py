"""
notifier.py – Windows toast notification + HTML summary generation.

Toast strategy:
  1. Try BurntToast (PowerShell module) – supports launch + action buttons.
  2. Fall back to native Windows.UI.Notifications via PowerShell – works on
     any modern Windows 10/11 without extra modules.

Clicking the toast body (or the "Full summary" button) opens summary.html
via protocol activation (file:/// URI). The HTML is always written first so
it is available even if the toast fails.
"""
from __future__ import annotations

import datetime
import html
import json
import logging
import math
import pathlib
import subprocess
from typing import Dict, Optional

from tracker.config import DATA_DIR
from tracker.day import format_duration

logger = logging.getLogger(__name__)

SUMMARY_PATH = DATA_DIR / "summary.html"

# App ID shown in Action Center
_APP_ID = "ProductivityTracker"


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------
def notify_milestone(
    completed_hours: int,
    total_seconds: int,
    start_time: Optional[str],
    app_counts: Dict[str, int],
    target_hours: int = 8,
    top_n: int = 4,
    min_seconds: int = 60,
    unproductive: Optional[Dict[str, int]] = None,
    notify_every_hours: int = 2,
    local_api_port: int = 18765,
) -> None:
    """Write summary.html and show a Windows toast that opens it on click."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    remaining = max(0, target_hours * 3600 - total_seconds)
    from tracker.day import format_duration_hms

    _write_summary_html(
        total_seconds,
        start_time,
        app_counts,
        target_left=format_duration_hms(remaining),
        target_hours=target_hours,
        unproductive=unproductive,
        notify_every_hours=notify_every_hours,
        local_api_port=local_api_port,
    )

    toast_text = _build_toast_text(
        completed_hours, total_seconds, start_time, app_counts,
        target_hours, top_n, min_seconds, unproductive=unproductive,
    )
    _show_toast(toast_text, SUMMARY_PATH)


# Keep old name as alias so --test-alert still works
def notify_8h(
    total_seconds: int,
    start_time: Optional[str],
    app_counts: Dict[str, int],
    top_n: int = 4,
    min_seconds: int = 60,
    is_reminder: bool = False,
    unproductive: Optional[Dict[str, int]] = None,
    notify_every_hours: int = 2,
    local_api_port: int = 18765,
) -> None:
    completed = total_seconds // 3600
    notify_milestone(
        completed_hours=max(completed, 8),
        total_seconds=total_seconds,
        start_time=start_time,
        app_counts=app_counts,
        target_hours=8,
        top_n=top_n,
        min_seconds=min_seconds,
        unproductive=unproductive,
        notify_every_hours=notify_every_hours,
        local_api_port=local_api_port,
    )


# ---------------------------------------------------------------------------
# Toast text builder
# ---------------------------------------------------------------------------
def _build_toast_text(
    completed_hours: int,
    total_seconds: int,
    start_time: Optional[str],
    app_counts: Dict[str, int],
    target_hours: int,
    top_n: int,
    min_seconds: int,
    unproductive: Optional[Dict[str, int]] = None,
) -> str:
    total_fmt = format_duration(total_seconds)
    start_part = f" (started {start_time})" if start_time else ""
    if completed_hours == target_hours:
        prefix = f"{target_hours}h target reached!"
    elif completed_hours > target_hours:
        prefix = f"{completed_hours}h active"
    else:
        prefix = f"{completed_hours}h active"

    # Sort apps by usage descending; drop "Other" and < min_seconds
    ranked = sorted(
        [(app, s) for app, s in app_counts.items() if app != "Other" and s >= min_seconds],
        key=lambda x: -x[1],
    )
    top = ranked[:top_n]
    rest = ranked[top_n:]
    others_in_list = sum(s for _, s in rest)
    # Also add "Other" bucket
    other_secs = app_counts.get("Other", 0)
    total_others = others_in_list + other_secs

    app_parts = [f"{a} {format_duration(s)}" for a, s in top]
    if rest or (total_others >= min_seconds):
        n_hidden = len(rest) + (1 if other_secs >= min_seconds else 0)
        if n_hidden:
            app_parts.append(f"+{n_hidden} others {format_duration(total_others)}")

    apps_line = " · ".join(app_parts) if app_parts else "No app data yet"
    unprod_total = sum((unproductive or {}).values())
    unprod_part = f" · {format_duration(unprod_total)} unproductive" if unprod_total > 0 else ""
    return f"{prefix}: {total_fmt} active{start_part}{unprod_part}\n{apps_line}"


# ---------------------------------------------------------------------------
# Toast dispatch
# ---------------------------------------------------------------------------
def _summary_file_uri(summary_path: pathlib.Path | str) -> str:
    """Return a proper file:/// URI for the summary HTML path."""
    return pathlib.Path(summary_path).resolve().as_uri()


def _show_toast(body: str, summary_path: pathlib.Path | str) -> None:
    summary_uri = _summary_file_uri(summary_path)
    if _try_burnttoast(body, summary_uri):
        return
    _try_native_toast(body, summary_uri)


def _try_burnttoast(body: str, summary_uri: str) -> bool:
    """Attempt to show a toast via BurntToast (body click + button open summary)."""
    # Escape single-quotes for PowerShell single-quoted strings
    body_ps = body.replace("'", "''")
    uri_ps = summary_uri.replace("'", "''")

    # Launch/ActivationType Protocol makes body click open the summary.
    # Omit -AppId: BurntToast 1.0+ no longer accepts a custom AppId.
    script = f"""
$ErrorActionPreference = 'Stop'
Import-Module BurntToast -ErrorAction Stop
$text1 = New-BTText -Content 'Productivity Tracker'
$text2 = New-BTText -Content '{body_ps}'
$binding = New-BTBinding -Children $text1, $text2
$visual = New-BTVisual -BindingGeneric $binding
$button = New-BTButton -Content 'Full summary' -Arguments '{uri_ps}' -ActivationType Protocol
$actions = New-BTAction -Buttons $button
$content = New-BTContent -Visual $visual -Actions $actions -Launch '{uri_ps}' -ActivationType Protocol
Submit-BTNotification -Content $content
"""
    return _run_ps(script)


def _try_native_toast(body: str, summary_uri: str) -> None:
    """Show a toast via Windows.UI.Notifications (native, no extra modules)."""
    body_xml = html.escape(body)
    uri_xml = html.escape(summary_uri)

    script = f"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null

$xml = @"
<toast launch="{uri_xml}" activationType="protocol">
  <visual>
    <binding template="ToastGeneric">
      <text>Productivity Tracker</text>
      <text>{body_xml}</text>
    </binding>
  </visual>
  <actions>
    <action content="Full summary" arguments="{uri_xml}" activationType="protocol"/>
  </actions>
</toast>
"@
$doc = [Windows.Data.Xml.Dom.XmlDocument]::new()
$doc.LoadXml($xml)
$toast = [Windows.UI.Notifications.ToastNotification]::new($doc)
$notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{_APP_ID}')
$notifier.Show($toast)
"""
    _run_ps(script)


def _run_ps(script: str) -> bool:
    """Run a PowerShell script. Returns True on success."""
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            timeout=15,
        )
        if result.returncode != 0:
            err = result.stderr.decode(errors="replace").strip()
            logger.debug("PowerShell toast failed (rc=%d): %s", result.returncode, err)
            return False
        return True
    except Exception as exc:
        logger.warning("_run_ps failed: %s", exc)
        return False


# ---------------------------------------------------------------------------
# HTML summary
# ---------------------------------------------------------------------------
def _notify_options_html(selected: int) -> str:
    """Build <option> list for notify_every_hours (1–8)."""
    selected = max(1, min(8, int(selected or 2)))
    parts = []
    for h in range(1, 9):
        sel = " selected" if h == selected else ""
        label = f"{h} hour" if h == 1 else f"{h} hours"
        parts.append(f'<option value="{h}"{sel}>{label}</option>')
    return "\n        ".join(parts)


# Inline stroke icons (Lucide-style). Kept tiny for the HTML summary.
_ICONS: Dict[str, str] = {
    "activity": '<polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/>',
    "play": '<polygon points="6 3 20 12 6 21 6 3"/>',
    "target": (
        '<circle cx="12" cy="12" r="10"/><circle cx="12" cy="12" r="6"/>'
        '<circle cx="12" cy="12" r="2"/>'
    ),
    "pause": (
        '<rect x="6" y="4" width="4" height="16"/><rect x="14" y="4" width="4" height="16"/>'
    ),
    "zap": '<polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/>',
    "coffee": (
        '<path d="M17 8h1a4 4 0 1 1 0 8h-1"/><path d="M3 8h14v9a4 4 0 0 1-4 4H7a4 4 0 0 1-4-4Z"/>'
        '<line x1="6" y1="2" x2="6" y2="4"/><line x1="10" y1="2" x2="10" y2="4"/>'
        '<line x1="14" y1="2" x2="14" y2="4"/>'
    ),
    "utensils": (
        '<path d="M3 2v7c0 1.1.9 2 2 2h4a2 2 0 0 0 2-2V2"/>'
        '<path d="M7 2v20"/><path d="M21 15V2a5 5 0 0 0-5 5v6c0 1.1.9 2 2 2h3Zm0 0v7"/>'
    ),
    "moon": '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>',
    "lock": (
        '<rect x="3" y="11" width="18" height="11" rx="2"/>'
        '<path d="M7 11V7a5 5 0 0 1 10 0v4"/>'
    ),
    "monitor": (
        '<rect x="2" y="3" width="20" height="14" rx="2"/>'
        '<line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/>'
    ),
    "settings": (
        '<line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/>'
        '<line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/>'
        '<line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/>'
        '<line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/>'
        '<line x1="17" y1="16" x2="23" y2="16"/>'
    ),
    "flag": (
        '<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z"/>'
        '<line x1="4" y1="22" x2="4" y2="15"/>'
    ),
    "globe": (
        '<circle cx="12" cy="12" r="10"/>'
        '<line x1="2" y1="12" x2="22" y2="12"/>'
        '<path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10'
        ' 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/>'
    ),
    "code": (
        '<polyline points="16 18 22 12 16 6"/>'
        '<polyline points="8 6 2 12 8 18"/>'
    ),
    "camera": (
        '<path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/>'
        '<circle cx="12" cy="13" r="4"/>'
    ),
    "box": (
        '<path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/>'
        '<polyline points="3.27 6.96 12 12.01 20.73 6.96"/>'
        '<line x1="12" y1="22.08" x2="12" y2="12"/>'
    ),
    "video": (
        '<polygon points="23 7 16 12 23 17 23 7"/>'
        '<rect x="1" y="5" width="15" height="14" rx="2"/>'
    ),
    "mail": (
        '<path d="M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z"/>'
        '<polyline points="22,6 12,13 2,6"/>'
    ),
    "message": (
        '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>'
    ),
    "folder": (
        '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/>'
    ),
    "file": (
        '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>'
        '<polyline points="14 2 14 8 20 8"/>'
    ),
    "terminal": (
        '<polyline points="4 17 10 11 4 5"/><line x1="12" y1="19" x2="20" y2="19"/>'
    ),
    "music": (
        '<path d="M9 18V5l12-2v13"/>'
        '<circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>'
    ),
    "table": (
        '<rect x="3" y="3" width="18" height="18" rx="2"/>'
        '<line x1="3" y1="9" x2="21" y2="9"/><line x1="3" y1="15" x2="21" y2="15"/>'
        '<line x1="9" y1="3" x2="9" y2="21"/><line x1="15" y1="3" x2="15" y2="21"/>'
    ),
    "users": (
        '<path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/>'
        '<circle cx="9" cy="7" r="4"/>'
        '<path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>'
    ),
    "laptop": (
        '<rect x="2" y="4" width="20" height="12" rx="2"/>'
        '<line x1="2" y1="20" x2="22" y2="20"/>'
    ),
    "image": (
        '<rect x="3" y="3" width="18" height="18" rx="2"/>'
        '<circle cx="8.5" cy="8.5" r="1.5"/>'
        '<polyline points="21 15 16 10 5 21"/>'
    ),
    "hash": (
        '<line x1="4" y1="9" x2="20" y2="9"/><line x1="4" y1="15" x2="20" y2="15"/>'
        '<line x1="10" y1="3" x2="8" y2="21"/><line x1="16" y1="3" x2="14" y2="21"/>'
    ),
}

_UNPROD_ICONS = {
    "Idle": "pause",
    "Break": "coffee",
    "Lunch": "utensils",
    "Locked": "lock",
    "Sleep": "moon",
}

# Keyword → icon (first match wins). Keys are lowercase substrings of app names.
_APP_ICON_RULES: tuple[tuple[str, str], ...] = (
    ("chrome", "globe"),
    ("edge", "globe"),
    ("firefox", "globe"),
    ("brave", "globe"),
    ("opera", "globe"),
    ("browser", "globe"),
    ("cursor", "code"),
    ("visual studio code", "code"),
    ("vs code", "code"),
    ("code - oss", "code"),
    ("notepad++", "code"),
    ("sublime", "code"),
    ("intellij", "code"),
    ("pycharm", "code"),
    ("webstorm", "code"),
    ("android studio", "code"),
    ("remote desktop", "laptop"),
    ("mstsc", "laptop"),
    ("anydesk", "laptop"),
    ("teamviewer", "laptop"),
    ("lightshot", "camera"),
    ("snipping", "camera"),
    ("sharex", "camera"),
    ("greenshot", "camera"),
    ("screenshot", "camera"),
    ("teams", "video"),
    ("zoom", "video"),
    ("webex", "video"),
    ("skype", "video"),
    ("meeting", "flag"),
    ("outlook", "mail"),
    ("mail", "mail"),
    ("thunderbird", "mail"),
    ("slack", "message"),
    ("discord", "message"),
    ("whatsapp", "message"),
    ("telegram", "message"),
    ("spotify", "music"),
    ("vlc", "music"),
    ("itunes", "music"),
    ("excel", "table"),
    ("spreadsheet", "table"),
    ("word", "file"),
    ("notepad", "file"),
    ("onenote", "file"),
    ("acrobat", "file"),
    ("pdf", "file"),
    ("powerpnt", "file"),
    ("powerpoint", "file"),
    ("explorer", "folder"),
    ("file explorer", "folder"),
    ("powershell", "terminal"),
    ("windows terminal", "terminal"),
    ("cmd.exe", "terminal"),
    ("command prompt", "terminal"),
    ("windows powershell", "terminal"),
    ("git", "hash"),
    ("github", "hash"),
    ("other", "box"),
)

# Stable variety for unrecognized apps (not all the same monitor icon).
_APP_ICON_FALLBACKS = (
    "monitor",
    "laptop",
    "folder",
    "file",
    "hash",
    "settings",
    "users",
    "image",
    "box",
    "activity",
)


def _icon(name: str, cls: str = "ic") -> str:
    """Return an inline SVG icon markup string."""
    path = _ICONS.get(name, _ICONS["monitor"])
    return (
        f'<svg class="{cls}" viewBox="0 0 24 24" aria-hidden="true">'
        f"{path}</svg>"
    )


def _app_icon_name(app_name: str) -> str:
    """Pick a distinct icon key for an app display name."""
    lower = (app_name or "").lower()
    for needle, icon in _APP_ICON_RULES:
        if needle in lower:
            return icon
    # Stable hash so the same unknown app always gets the same icon
    h = sum(ord(c) for c in lower) if lower else 0
    return _APP_ICON_FALLBACKS[h % len(_APP_ICON_FALLBACKS)]


def _label_with_icon(icon_name: str, text: str, *, escape_text: bool = True) -> str:
    label = html.escape(text) if escape_text else text
    return f'<span class="il">{_icon(icon_name)}<span>{label}</span></span>'


def _honeycomb_svg() -> str:
    """Soft sparse honeycomb atmosphere for the summary background.

    Uses a compact repeating tile with intentional missing cells so the
    lattice feels organic, plus a few accent hexes. Kept tiny for HTML size.
    """
    # Tile: pointy-top hexes, some slots left empty for soft “disconnects”
    # Positions in a 56×64 tile (odd rows offset by half width)
    r = 8.0
    slots = (
        # (cx, cy, opacity, stroke) — skip a few neighbors on purpose
        (14, 10, 0.55, 1.25),
        (42, 10, 0.40, 1.2),
        # (70 would be next — omitted)
        (28, 26, 0.48, 1.3),
        # (0, 26) omitted — gap
        (14, 42, 0.35, 1.2),
        (42, 42, 0.60, 1.35),
        (28, 58, 0.45, 1.25),
        # (56, 58) omitted
    )

    def hex_points(cx: float, cy: float) -> str:
        pts = []
        for i in range(6):
            ang = math.radians(60 * i - 30)
            pts.append(f"{cx + r * math.cos(ang):.2f},{cy + r * math.sin(ang):.2f}")
        return " ".join(pts)

    tile_paths = []
    for cx, cy, op, sw in slots:
        tile_paths.append(
            f'<polygon points="{hex_points(cx, cy)}" fill="none" '
            f'stroke="currentColor" stroke-width="{sw}" opacity="{op}"/>'
        )

    accents = (
        (90, 140, 0.55, 1.4, 0.9),
        (620, 220, 0.42, 1.35, 0.75),
        (180, 560, 0.48, 1.3, 1.05),
        (510, 720, 0.38, 1.4, 0.7),
        (320, 980, 0.50, 1.35, 0.85),
    )
    accent_paths = []
    for cx, cy, op, sw, sc in accents:
        accent_paths.append(
            f'<polygon points="{hex_points(0, 0)}" transform="translate({cx} {cy}) scale({sc})" '
            f'fill="none" stroke="currentColor" stroke-width="{sw}" opacity="{op}"/>'
        )

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 1200" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
    <defs>
      <pattern id="honey" width="56" height="64" patternUnits="userSpaceOnUse">
        {"".join(tile_paths)}
      </pattern>
    </defs>
    <rect width="800" height="1200" fill="url(#honey)" opacity=".85"/>
    <g class="hc-accent" stroke-linejoin="round">{"".join(accent_paths)}</g>
  </svg>"""


def _app_rows_html(app_counts: Dict[str, int]) -> str:
    ranked = sorted([(a, s) for a, s in app_counts.items() if s > 0], key=lambda x: -x[1])
    if not ranked:
        return '<p class="nd">No app data recorded yet.</p>'
    max_secs = ranked[0][1]
    row_parts = []
    for app_name, secs in ranked:
        bar_w = int(secs / max_secs * 100)
        app_icon = _app_icon_name(app_name)
        row_parts.append(
            f'<div class="ar">'
            f'<span class="an">{_label_with_icon(app_icon, app_name)}</span>'
            f'<span class="ad">{html.escape(format_duration(secs))}</span>'
            f'<div class="abt"><div class="abf" style="width:{bar_w}%"></div></div>'
            f'</div>'
        )
    return '<div class="alg">\n' + "\n".join(row_parts) + "\n</div>"


def _unprod_rows_html(unproductive: Optional[Dict[str, int]]) -> str:
    unprod = {k: v for k, v in (unproductive or {}).items() if v > 0}
    order = ("Idle", "Break", "Lunch", "Locked", "Sleep")
    unprod_ranked = sorted(
        [(k, unprod[k]) for k in order if k in unprod],
        key=lambda x: -x[1],
    )
    if not unprod_ranked:
        return '<p class="nd">No unproductive time recorded yet.</p>'
    unprod_max = unprod_ranked[0][1]
    u_parts = []
    for label, secs in unprod_ranked:
        bar_w = int(secs / unprod_max * 100)
        ic = _UNPROD_ICONS.get(label, "pause")
        u_parts.append(
            f'<div class="ar">'
            f'<span class="an">{_label_with_icon(ic, label)}</span>'
            f'<span class="ad mute">{html.escape(format_duration(secs))}</span>'
            f'<div class="abt"><div class="abf mute" style="width:{bar_w}%"></div></div>'
            f'</div>'
        )
    return '<div class="alg">\n' + "\n".join(u_parts) + "\n</div>"


def build_day_summary(
    *,
    date_label: str,
    total_seconds: int,
    start_time: Optional[str],
    app_counts: Dict[str, int],
    target_hours: int = 8,
    unproductive: Optional[Dict[str, int]] = None,
    is_today: bool = False,
) -> dict:
    """Build a JSON-serializable day summary for the summary page / local API."""
    from tracker.day import format_duration_hms

    target_secs = target_hours * 3600
    progress_pct = min(100, int(total_seconds / target_secs * 100)) if target_secs > 0 else 0
    goal_reached = total_seconds >= target_secs
    remaining = max(0, target_secs - total_seconds)
    unprod = {k: v for k, v in (unproductive or {}).items() if v > 0}
    unprod_total = sum(unprod.values())
    total_fmt = format_duration(total_seconds)

    # Estimated log-off = now + remaining active time (today only).
    if goal_reached:
        log_off_time = "Done!"
    elif is_today and remaining > 0:
        log_off_at = datetime.datetime.now() + datetime.timedelta(seconds=remaining)
        log_off_time = log_off_at.strftime("%I:%M %p").lstrip("0")
    else:
        log_off_time = "—"

    return {
        "date": date_label,
        "is_today": bool(is_today),
        "start_time": start_time or "—",
        "total_active": total_fmt,
        "total_active_seconds": int(total_seconds),
        "target_hours": int(target_hours),
        "target_left": "Done!" if goal_reached else format_duration_hms(remaining),
        "remaining_seconds": int(remaining),
        "log_off_time": log_off_time,
        "progress_pct": progress_pct,
        "goal_reached": goal_reached,
        "unproductive_total": format_duration(unprod_total),
        "apps_html": _app_rows_html(app_counts),
        "unprod_html": _unprod_rows_html(unprod),
        "updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
    }


def build_history_bundle(
    *,
    target_hours: int = 8,
    day_cutoff_hour: int = 4,
) -> dict:
    """Load all stored days into an embeddable {{dates, today, days}} bundle."""
    from tracker import day, storage

    db = storage.Storage()
    try:
        today = day.logical_date(day_cutoff_hour)
        today_str = day.format_date(today)
        date_list = [day.format_date(d) for d in db.all_dates()]
        if today_str not in date_list:
            date_list.append(today_str)
            date_list.sort()

        days: dict[str, dict] = {}
        for date_str in date_list:
            d = day.parse_date(date_str)
            record = db.load_today(d)
            apps = db.load_app_usage(d)
            days[date_str] = build_day_summary(
                date_label=date_str,
                total_seconds=record.total_active_seconds,
                start_time=record.start_time,
                app_counts=apps,
                target_hours=target_hours,
                unproductive={
                    "Idle": record.idle_seconds,
                    "Break": record.break_seconds,
                    "Lunch": record.lunch_seconds,
                    "Locked": record.locked_seconds,
                    "Sleep": record.sleep_seconds,
                },
                is_today=(d == today),
            )
        return {"dates": date_list, "today": today_str, "days": days}
    finally:
        db.close()


def _write_summary_html(
    total_seconds: int,
    start_time: Optional[str],
    app_counts: Dict[str, int],
    date_label: Optional[str] = None,
    target_left: Optional[str] = None,
    target_hours: int = 8,
    unproductive: Optional[Dict[str, int]] = None,
    notify_every_hours: int = 2,
    local_api_port: int = 18765,
) -> None:
    if not date_label:
        date_label = datetime.date.today().isoformat()

    summary = build_day_summary(
        date_label=date_label,
        total_seconds=total_seconds,
        start_time=start_time,
        app_counts=app_counts,
        target_hours=target_hours,
        unproductive=unproductive,
        is_today=True,
    )
    # Prefer caller-supplied target_left when provided (matches prior CLI formatting)
    if target_left is not None and not summary["goal_reached"]:
        summary["target_left"] = target_left

    total_fmt = summary["total_active"]
    now_str = summary["updated"]
    progress_pct = summary["progress_pct"]
    goal_reached = summary["goal_reached"]
    start_disp = html.escape(summary["start_time"])
    target_left_disp = html.escape(summary["target_left"])
    goal_label = " — goal reached!" if goal_reached else ""
    unprod_fmt = summary["unproductive_total"]
    rows_html = summary["apps_html"]
    unprod_rows_html = summary["unprod_html"]
    if goal_reached:
        logoff_disp = "Done!"
        logoff_cls = "ks mute"
    elif summary.get("log_off_time") not in (None, "—"):
        logoff_disp = f"Log off · {html.escape(summary['log_off_time'])}"
        logoff_cls = "ks"
    else:
        logoff_disp = "Log off · —"
        logoff_cls = "ks mute"

    # Embed full history so date browsing works even if the running tracker
    # process is still on an older API without /days and /day.
    try:
        from tracker import config as config_mod
        history = build_history_bundle(
            target_hours=target_hours,
            day_cutoff_hour=int(config_mod.cfg.get("day_cutoff_hour", 4)),
        )
        # Prefer the live snapshot just written for today's card
        history.setdefault("days", {})[date_label] = {
            **summary,
            "is_today": True,
            "target_left": summary["target_left"],
        }
    except Exception as exc:
        logger.warning("Could not embed history bundle: %s", exc)
        history = {
            "dates": [date_label],
            "today": date_label,
            "days": {date_label: {**summary, "is_today": True}},
        }
    # Prevent </script> breakouts inside embedded HTML fragments
    history_json = json.dumps(history, ensure_ascii=False).replace("<", "\\u003c")

    content = f"""<!DOCTYPE html>
<html lang="en" data-theme="auto">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Time Tracker — {html.escape(date_label)}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Inter:opsz,wght@14..32,300..700&display=swap" rel="stylesheet">
<style>
/* ── Tokens ──────────────────────────────────────────────── */
:root {{
  --bg:   #dfe3ff;
  --tx:   #1a1740;  --tm: #5a5880;  --ts: #9896b8;
  --ac:   #4f46e5;  --ac2: #9333ea;
  /* glass surface */
  --sf:   rgba(255,255,255,.18);
  --sfh:  rgba(255,255,255,.28);
  --bd:   rgba(255,255,255,.45);
  --bdi:  rgba(255,255,255,.60);  /* inner top-edge highlight */
  --sh:   0 8px 32px rgba(79,70,229,.14), 0 2px 8px rgba(0,0,0,.06);
  --bl:   blur(28px) saturate(200%);
  --r:    20px;
  /* blob colours */
  --b1: #818cf8;  --bo1: .60;
  --b2: #c084fc;  --bo2: .55;
  --b3: #67e8f9;  --bo3: .40;
  --hc: rgba(79,70,229,.28);
  --hc2: rgba(147,51,234,.18);
}}
[data-theme="dark"] {{
  --bg:   #07080f;
  --tx:   #f1f5f9;  --tm: #94a3b8;  --ts: #475569;
  --ac:   #818cf8;  --ac2: #a78bfa;
  --sf:   rgba(255,255,255,.07);
  --sfh:  rgba(255,255,255,.12);
  --bd:   rgba(255,255,255,.12);
  --bdi:  rgba(255,255,255,.10);
  --sh:   0 8px 40px rgba(0,0,0,.45), 0 2px 8px rgba(0,0,0,.3);
  --b1: #4338ca;  --bo1: .45;
  --b2: #7c3aed;  --bo2: .40;
  --b3: #0891b2;  --bo3: .30;
  --hc: rgba(199,210,254,.42);
  --hc2: rgba(221,214,254,.26);
}}
@media (prefers-color-scheme:dark) {{
  :root:not([data-theme="light"]) {{
    --bg:   #07080f;
    --tx:   #f1f5f9;  --tm: #94a3b8;  --ts: #475569;
    --ac:   #818cf8;  --ac2: #a78bfa;
    --sf:   rgba(255,255,255,.07);
    --sfh:  rgba(255,255,255,.12);
    --bd:   rgba(255,255,255,.12);
    --bdi:  rgba(255,255,255,.10);
    --sh:   0 8px 40px rgba(0,0,0,.45), 0 2px 8px rgba(0,0,0,.3);
    --b1: #4338ca;  --bo1: .45;
    --b2: #7c3aed;  --bo2: .40;
    --b3: #0891b2;  --bo3: .30;
    --hc: rgba(199,210,254,.42);
    --hc2: rgba(221,214,254,.26);
  }}
}}

/* ── Reset ───────────────────────────────────────────────── */
*,*::before,*::after {{box-sizing:border-box;margin:0;padding:0}}
@media (prefers-reduced-motion:reduce) {{
  *,*::before,*::after {{transition-duration:.01ms!important;animation-duration:.01ms!important}}
}}

/* ── Page canvas ─────────────────────────────────────────── */
body {{
  font-family:'Inter',system-ui,-apple-system,'Segoe UI',sans-serif;
  background: var(--bg);
  color: var(--tx);
  min-height: 100vh;
  padding: 28px 16px 52px;
  transition: background .35s, color .35s;
  overflow-x: hidden;
}}

/* ── Blobs (vivid orbs that make the blur visible) ───────── */
.blob {{
  position: fixed;
  border-radius: 50%;
  filter: blur(90px);
  pointer-events: none;
  z-index: 0;
  transition: background .35s;
}}
.b1 {{ width:500px; height:500px; top:-140px; left:-100px;
       background:var(--b1); opacity:var(--bo1); }}
.b2 {{ width:420px; height:420px; bottom:-120px; right:-80px;
       background:var(--b2); opacity:var(--bo2); }}
.b3 {{ width:300px; height:300px; top:38%; right:8%;
       background:var(--b3); opacity:var(--bo3); }}

/* ── Honeycomb atmosphere (soft lattice behind glass) ─────── */
.honeycomb {{
  position: fixed; inset: -14%;
  width: 128%; height: 128%;
  pointer-events: none; z-index: 0;
  overflow: hidden;
  /* Soft vignette: denser at edges, quieter behind content */
  -webkit-mask-image: radial-gradient(ellipse 72% 68% at 50% 42%,
    transparent 8%, rgba(0,0,0,.35) 32%, rgba(0,0,0,.85) 62%, #000 100%);
  mask-image: radial-gradient(ellipse 72% 68% at 50% 42%,
    transparent 8%, rgba(0,0,0,.35) 32%, rgba(0,0,0,.85) 62%, #000 100%);
}}
.honeycomb svg {{
  position: absolute; inset: 0;
  width: 100%; height: 100%;
  color: var(--hc);
  transform: rotate(-9deg);
  transform-origin: center center;
}}
.honeycomb .hc-accent {{ color: var(--hc2); }}

/* ── Content above blobs ─────────────────────────────────── */
.wrap {{ max-width:640px; margin:0 auto; position:relative; z-index:1; }}

/* ── Glass card ──────────────────────────────────────────── */
.gl {{
  background: var(--sf);
  backdrop-filter: var(--bl);
  -webkit-backdrop-filter: var(--bl);
  border: 1px solid var(--bd);
  border-radius: var(--r);
  box-shadow: var(--sh), inset 0 1px 0 var(--bdi);
}}

/* ── Header ──────────────────────────────────────────────── */
.hd {{
  display:flex; flex-direction:column; gap:8px;
  margin-bottom: 24px;
}}
.hd-row {{
  display:flex; align-items:center; justify-content:space-between;
  gap:12px; flex-wrap:nowrap;
}}
.hd h1  {{
  font-size:.95rem; font-weight:600; letter-spacing:-.02em;
  white-space:nowrap; flex-shrink:0; margin:0;
}}
.hd .dt {{ font-size:.72rem; color:var(--tm); margin-top:3px; }}
.date-nav {{
  display:flex; align-items:center; gap:6px; flex:1; justify-content:center;
  min-width:0; flex-wrap:nowrap;
}}
.date-nav button, .date-nav input[type="date"] {{
  font:inherit; font-size:.75rem; font-weight:600; color:var(--tx);
  background:var(--sf); border:1px solid var(--bd); border-radius:10px;
  backdrop-filter:var(--bl); -webkit-backdrop-filter:var(--bl);
  box-shadow: inset 0 1px 0 var(--bdi);
  padding:6px 10px; cursor:pointer;
  position:relative; z-index:2; pointer-events:auto;
}}
.date-nav button:hover:not(:disabled) {{ background:var(--sfh); color:var(--ac); }}
.date-nav button:disabled {{ opacity:.4; cursor:default; }}
.date-nav input[type="date"] {{
  min-width:9.5rem; max-width:100%; color-scheme:light dark;
}}
.nav-hint {{ font-size:.67rem; color:var(--ts); text-align:center; }}
.nav-hint.err {{ color:#dc2626; }}
@media (max-width:520px) {{
  .hd-row {{ flex-wrap:wrap; }}
  .date-nav {{ order:3; flex:1 1 100%; justify-content:flex-start; }}
}}

/* ── Theme toggle ────────────────────────────────────────── */
.tb {{
  width:38px; height:38px; border-radius:12px;
  border:1px solid var(--bd); background:var(--sf);
  backdrop-filter:var(--bl); -webkit-backdrop-filter:var(--bl);
  box-shadow: inset 0 1px 0 var(--bdi);
  color:var(--tm); cursor:pointer;
  display:flex; align-items:center; justify-content:center;
  transition:background .2s, color .2s; flex-shrink:0;
}}
.tb:hover {{ background:var(--sfh); color:var(--ac); }}
.tb svg  {{ width:15px; height:15px; fill:none; stroke:currentColor;
            stroke-width:2; stroke-linecap:round; stroke-linejoin:round; }}

/* ── KPI strip ───────────────────────────────────────────── */
.kg {{ display:grid; grid-template-columns:repeat(4,1fr); gap:10px; margin-bottom:12px; }}
.kp {{ padding:18px 10px; text-align:center; }}
.kv {{ font-size:1.25rem; font-weight:700; letter-spacing:-.035em; line-height:1; color:var(--tx); }}
.kp.hi .kv {{ color:var(--ac); }}
.kp.lo .kv {{ color:var(--tm); }}
.kl {{ font-size:.67rem; color:var(--tm); margin-top:6px; line-height:1.3;
       display:flex; align-items:center; justify-content:center; gap:5px; }}
.kl .ic {{ width:11px; height:11px; flex-shrink:0; opacity:.85; }}
.ks {{ font-size:.68rem; font-weight:600; color:var(--ac); margin-top:6px; line-height:1.3; }}
.ks.mute {{ color:var(--ts); font-weight:500; }}

/* ── Icon + label ────────────────────────────────────────── */
.il {{ display:inline-flex; align-items:center; gap:7px; min-width:0; max-width:100%; }}
.il > span {{ overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
.ic {{
  width:14px; height:14px; flex-shrink:0;
  fill:none; stroke:currentColor; stroke-width:2;
  stroke-linecap:round; stroke-linejoin:round; opacity:.75;
}}

/* ── Progress card ───────────────────────────────────────── */
.pc {{ padding:20px; margin-bottom:12px; }}
.ph {{ display:flex; justify-content:space-between; align-items:baseline; margin-bottom:10px; }}
.pt {{ font-size:.73rem; color:var(--tm); font-weight:500; }}
.pp {{ font-size:.78rem; font-weight:600; color:var(--ac); }}
.ptr {{
  height:9px; background:rgba(0,0,0,.08); border-radius:100px; overflow:hidden;
  box-shadow: inset 0 1px 2px rgba(0,0,0,.12);
}}
[data-theme="dark"] .ptr {{ background:rgba(255,255,255,.08); }}
.pf {{
  height:100%; border-radius:100px;
  background:linear-gradient(90deg, var(--ac), var(--ac2));
  box-shadow: 0 0 12px rgba(99,102,241,.55);
  transition: width .5s cubic-bezier(.34,1.56,.64,1);
}}
.ps {{ font-size:.69rem; color:var(--ts); margin-top:7px; }}

/* ── App / category breakdown ────────────────────────────── */
.apc {{ padding:20px; }}
.aph {{
  display:flex; align-items:center; justify-content:space-between; gap:12px;
  margin-bottom:14px;
}}
.apt {{
  font-size:.73rem; color:var(--tm); font-weight:500;
  display:inline-flex; align-items:center; gap:7px; min-width:0;
}}
.set > .apt {{ margin-bottom:14px; }}
.apt .ic {{ width:13px; height:13px; }}
.att {{
  font-size:.78rem; font-weight:700; color:var(--ac); white-space:nowrap;
  letter-spacing:-.02em;
}}
.att.mute {{ color:var(--tm); }}
.alg {{
  display:grid; grid-template-columns:1fr 1fr; gap:4px 18px;
}}
.ar  {{
  display:grid; grid-template-columns:1fr auto;
  gap:3px 10px; padding:9px 0;
  border-bottom:1px solid rgba(0,0,0,.06); align-items:center;
  min-width:0;
}}
[data-theme="dark"] .ar {{ border-bottom-color:rgba(255,255,255,.06); }}
.an {{ font-size:.82rem; font-weight:500; color:var(--tx); min-width:0; }}
.ad {{ font-size:.77rem; font-weight:600; color:var(--ac); white-space:nowrap; }}
.ad.mute {{ color:var(--tm); }}
.abt {{
  grid-column:1 / -1; height:3px;
  background:rgba(0,0,0,.07); border-radius:100px; overflow:hidden;
}}
[data-theme="dark"] .abt {{ background:rgba(255,255,255,.07); }}
.abf {{
  height:100%; border-radius:100px;
  background:linear-gradient(90deg, var(--ac), var(--ac2)); opacity:.65;
}}
.abf.mute {{
  background:linear-gradient(90deg, #64748b, #94a3b8); opacity:.75;
}}
.nd {{ font-size:.8rem; color:var(--ts); text-align:center; padding:18px 0; }}
.apc + .apc {{ margin-top:12px; }}

/* ── Settings ────────────────────────────────────────────── */
.set {{ padding:20px; margin-top:12px; }}
.set-row {{
  display:flex; align-items:center; justify-content:space-between; gap:12px;
  flex-wrap:wrap;
}}
.set label {{ font-size:.82rem; font-weight:500; color:var(--tx); }}
.set select {{
  font:inherit; font-size:.82rem; font-weight:600; color:var(--tx);
  background:var(--sfh); border:1px solid var(--bd); border-radius:10px;
  padding:8px 12px; cursor:pointer; min-width:7.5rem;
}}
.set select:focus {{ outline:2px solid var(--ac); outline-offset:1px; }}
.set-msg {{ font-size:.69rem; color:var(--ts); margin-top:10px; min-height:1em; }}
.set-msg.ok {{ color:var(--ac); }}
.set-msg.err {{ color:#dc2626; }}

/* ── Footer ──────────────────────────────────────────────── */
.ft {{ text-align:center; font-size:.67rem; color:var(--ts); margin-top:22px; }}

/* ── Goal celebration (party poppers) ─────────────────────── */
.celebrate {{
  position: fixed; inset: 0;
  pointer-events: none; z-index: 60;
  overflow: hidden;
}}
.celebrate .pop {{
  position: absolute; left: 50%; top: 40%;
  font-size: clamp(1.5rem, 3.8vw, 2.35rem);
  line-height: 1;
  will-change: transform, opacity;
  opacity: 0;
  transform: translate(-50%, -50%) scale(.18) rotate(0deg);
  animation: pop-burst 2.45s cubic-bezier(.18,.82,.22,1) forwards;
  animation-delay: var(--d, 0s);
}}
@keyframes pop-burst {{
  0%   {{ opacity:0; transform:translate(-50%,-50%) scale(.18) rotate(0deg); }}
  10%  {{ opacity:1; }}
  70%  {{ opacity:1; }}
  100% {{ opacity:0; transform:translate(calc(-50% + var(--x)), calc(-50% + var(--y)))
           scale(var(--s,1)) rotate(var(--r)); }}
}}

@media (max-width:520px) {{
  .kg {{ grid-template-columns:repeat(2,1fr); }}
  .alg {{ grid-template-columns:1fr; gap:0; }}
}}
@media (max-width:420px) {{
  .kv {{ font-size:1.05rem; }}
  .kg {{ gap:8px; }}
  .kp {{ padding:14px 8px; }}
}}
</style>
</head>
<body>

<!-- vivid orbs that give the blur something to work with -->
<div class="blob b1" aria-hidden="true"></div>
<div class="blob b2" aria-hidden="true"></div>
<div class="blob b3" aria-hidden="true"></div>
<!-- soft honeycomb atmosphere (sparse lattice + vignette) -->
<div class="honeycomb" aria-hidden="true">
  {_honeycomb_svg()}
</div>
<!-- goal celebration layer (party poppers when 8h reached) -->
<div class="celebrate" id="celebrate" aria-hidden="true"></div>

<div class="wrap">

  <header class="hd">
    <div class="hd-row">
      <h1>Time Tracker</h1>
      <div class="date-nav" id="date-nav">
        <button type="button" id="date-prev" aria-label="Previous day">‹</button>
        <input type="date" id="date-pick" value="{html.escape(date_label)}" aria-label="Select date">
        <button type="button" id="date-next" aria-label="Next day">›</button>
        <button type="button" id="date-today" aria-label="Jump to today">Today</button>
      </div>
      <button class="tb" id="tb" aria-label="Toggle light / dark theme">
        <svg id="i-sun" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><line x1="12" y1="2" x2="12" y2="6"/><line x1="12" y1="18" x2="12" y2="22"/><line x1="4.93" y1="4.93" x2="7.76" y2="7.76"/><line x1="16.24" y1="16.24" x2="19.07" y2="19.07"/><line x1="2" y1="12" x2="6" y2="12"/><line x1="18" y1="12" x2="22" y2="12"/><line x1="4.93" y1="19.07" x2="7.76" y2="16.24"/><line x1="16.24" y1="7.76" x2="19.07" y2="4.93"/></svg>
        <svg id="i-moon" viewBox="0 0 24 24"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>
      </button>
    </div>
    <p class="nav-hint" id="nav-hint" hidden></p>
  </header>

  <!-- KPI cards -->
  <div class="kg">
    <div class="kp gl">
      <div class="kv" id="kpi-active">{html.escape(total_fmt)}</div>
      <div class="kl">{_icon("activity")}<span id="kpi-active-label">Active today</span></div>
    </div>
    <div class="kp gl">
      <div class="kv" id="kpi-start">{start_disp}</div>
      <div class="kl">{_icon("play")}<span>Started</span></div>
    </div>
    <div class="kp gl hi">
      <div class="kv" id="kpi-left">{target_left_disp}</div>
      <div class="kl">{_icon("target")}<span>Left to goal</span></div>
      <div class="{logoff_cls}" id="kpi-logoff">{logoff_disp}</div>
    </div>
    <div class="kp gl lo">
      <div class="kv" id="kpi-unprod">{html.escape(unprod_fmt)}</div>
      <div class="kl">{_icon("pause")}<span>Unproductive</span></div>
    </div>
  </div>

  <!-- Progress toward daily target -->
  <div class="gl pc">
    <div class="ph">
      <span class="pt" id="goal-title">{_label_with_icon("flag", f"Daily goal — {target_hours}h", escape_text=True)}</span>
      <span class="pp" id="goal-pct">{progress_pct}%</span>
    </div>
    <div class="ptr"><div class="pf" id="goal-bar" style="width:{progress_pct}%"></div></div>
    <p class="ps" id="goal-sub">{html.escape(total_fmt)} of {target_hours}h{goal_label}</p>
  </div>

  <!-- Productive (per-app) -->
  <div class="gl apc">
    <div class="aph">
      <p class="apt">{_icon("zap")}<span>Productive</span></p>
      <span class="att" id="apps-total">{html.escape(total_fmt)}</span>
    </div>
    <div id="apps-body">
{rows_html}
    </div>
  </div>

  <!-- Unproductive breakdown -->
  <div class="gl apc">
    <div class="aph">
      <p class="apt">{_icon("coffee")}<span>Unproductive</span></p>
      <span class="att mute" id="unprod-total">{html.escape(unprod_fmt)}</span>
    </div>
    <div id="unprod-body">
{unprod_rows_html}
    </div>
  </div>

  <!-- Notification settings (saved via localhost API on the tracker process) -->
  <div class="gl set">
    <p class="apt">{_icon("settings")}<span>Settings</span></p>
    <div class="set-row">
      <label for="notify-hours">Notify every</label>
      <select id="notify-hours" aria-label="Notify every N hours of active time">
        {_notify_options_html(notify_every_hours)}
      </select>
    </div>
    <p class="set-msg" id="set-msg">Change applies immediately while the tracker is running.</p>
  </div>

  <p class="ft" id="ft">Updated {html.escape(now_str)} &middot; refreshes every 60 s when viewing today &middot; data stored locally</p>
</div>

<script>
(function(){{
  var root=document.documentElement,
      btn=document.getElementById('tb'),
      sun=document.getElementById('i-sun'),
      moon=document.getElementById('i-moon');
  function eff(){{
    var s=localStorage.getItem('tt-theme');
    return(s==='dark'||s==='light')?s:
      (window.matchMedia('(prefers-color-scheme:dark)').matches?'dark':'light');
  }}
  function apply(t){{
    root.setAttribute('data-theme',t);
    sun.style.display  = t==='light' ? 'block' : 'none';
    moon.style.display = t==='dark'  ? 'block' : 'none';
  }}
  apply(eff());
  btn.addEventListener('click',function(){{
    var t=root.getAttribute('data-theme')==='dark'?'light':'dark';
    localStorage.setItem('tt-theme',t); apply(t);
  }});

  var BASE='http://127.0.0.1:{int(local_api_port)}';
  var API=BASE+'/config';
  var TT={history_json};
  var sel=document.getElementById('notify-hours');
  var msg=document.getElementById('set-msg');
  var pick=document.getElementById('date-pick');
  var prevBtn=document.getElementById('date-prev');
  var nextBtn=document.getElementById('date-next');
  var todayBtn=document.getElementById('date-today');
  var hint=document.getElementById('nav-hint');
  var dates=(TT.dates && TT.dates.slice) ? TT.dates.slice() : [];
  var todayStr=TT.today || pick.value;
  var minDate=dates.length ? dates[0] : shiftDate(todayStr, -365);
  var viewing=pick.value;
  var refreshTimer=null;
  var canBrowse=true;
  var didCelebrate=false;
  var INITIAL_GOAL={'true' if goal_reached else 'false'};

  function celebrate(){{
    if(window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    var layer=document.getElementById('celebrate');
    if(!layer) return;
    layer.innerHTML='';
    var n=20;
    for(var i=0;i<n;i++){{
      var el=document.createElement('span');
      el.className='pop';
      el.textContent='🎉';
      var ang=(Math.PI*2*i)/n + (Math.random()*0.45 - 0.22);
      var dist=110 + Math.random()*210;
      var x=Math.cos(ang)*dist;
      var y=Math.sin(ang)*dist - 40;
      el.style.setProperty('--x', x.toFixed(1)+'px');
      el.style.setProperty('--y', y.toFixed(1)+'px');
      el.style.setProperty('--r', ((Math.random()*80)-40).toFixed(1)+'deg');
      el.style.setProperty('--s', (0.85 + Math.random()*0.7).toFixed(2));
      el.style.setProperty('--d', (Math.random()*0.28).toFixed(2)+'s');
      layer.appendChild(el);
    }}
    setTimeout(function(){{ layer.innerHTML=''; }}, 3200);
  }}
  function maybeCelebrate(reached){{
    if(didCelebrate || !reached) return;
    didCelebrate=true;
    celebrate();
  }}

  function setMsg(text, kind){{
    msg.textContent=text;
    msg.className='set-msg'+(kind?' '+kind:'');
  }}
  function setHint(text, kind){{
    if(!text){{
      hint.textContent='';
      hint.hidden=true;
      hint.className='nav-hint';
      return;
    }}
    hint.hidden=false;
    hint.textContent=text;
    hint.className='nav-hint'+(kind?' '+kind:'');
  }}
  function shiftDate(iso, days){{
    var p=iso.split('-');
    var dt=new Date(Number(p[0]), Number(p[1])-1, Number(p[2]));
    dt.setDate(dt.getDate()+days);
    var y=dt.getFullYear();
    var m=String(dt.getMonth()+1).padStart(2,'0');
    var d=String(dt.getDate()).padStart(2,'0');
    return y+'-'+m+'-'+d;
  }}
  function formatLogOff(remainingSecs, isToday, goalReached){{
    if(goalReached) return 'Done!';
    if(!isToday || !remainingSecs || remainingSecs<=0) return '—';
    var t=new Date(Date.now()+remainingSecs*1000);
    var h=t.getHours(), m=t.getMinutes();
    var ap=h>=12?'PM':'AM';
    h=h%12; if(!h) h=12;
    return h+':'+String(m).padStart(2,'0')+' '+ap;
  }}
  function logOffLabel(d){{
    var t=d.log_off_time;
    if(d.remaining_seconds!=null && d.is_today){{
      t=formatLogOff(d.remaining_seconds, true, !!d.goal_reached);
    }}
    if(d.goal_reached || t==='Done!') return 'Done!';
    if(!t || t==='—') return 'Log off · —';
    return 'Log off · '+t;
  }}
  function emptyDay(dateStr){{
    var th=(TT.days && TT.days[todayStr] && TT.days[todayStr].target_hours) || 8;
    var isToday=dateStr===todayStr;
    var rem=th*3600;
    return {{
      date:dateStr,
      is_today:isToday,
      start_time:'—',
      total_active:'0m',
      total_active_seconds:0,
      target_hours:th,
      target_left:th+'h 00m 00s',
      remaining_seconds:rem,
      log_off_time:formatLogOff(rem, isToday, false),
      progress_pct:0,
      goal_reached:false,
      unproductive_total:'0m',
      apps_html:'<p class="nd">No app data recorded yet.</p>',
      unprod_html:'<p class="nd">No unproductive time recorded yet.</p>',
      updated:dateStr
    }};
  }}
  function updateNavButtons(){{
    prevBtn.disabled = !canBrowse || viewing<=minDate;
    nextBtn.disabled = !canBrowse || viewing>=todayStr;
    todayBtn.disabled = !canBrowse || viewing===todayStr;
    pick.disabled = false;
    pick.readOnly = false;
  }}
  function applyDay(d){{
    viewing=d.date;
    pick.value=d.date;
    document.title='Time Tracker — '+d.date;
    document.getElementById('kpi-active').textContent=d.total_active;
    document.getElementById('kpi-active-label').textContent=d.is_today?'Active today':'Active';
    document.getElementById('kpi-start').textContent=d.start_time||'—';
    document.getElementById('kpi-left').textContent=d.target_left;
    var logEl=document.getElementById('kpi-logoff');
    if(logEl){{
      logEl.textContent=logOffLabel(d);
      logEl.className='ks'+(d.goal_reached || !d.is_today ? ' mute' : '');
    }}
    document.getElementById('kpi-unprod').textContent=d.unproductive_total;
    document.getElementById('goal-pct').textContent=d.progress_pct+'%';
    document.getElementById('goal-bar').style.width=d.progress_pct+'%';
    document.getElementById('goal-sub').textContent=
      d.total_active+' of '+d.target_hours+'h'+(d.goal_reached?' — goal reached!':'');
    document.getElementById('apps-total').textContent=d.total_active;
    document.getElementById('apps-body').innerHTML=d.apps_html;
    document.getElementById('unprod-total').textContent=d.unproductive_total;
    document.getElementById('unprod-body').innerHTML=d.unprod_html;
    document.getElementById('ft').textContent=
      'Updated '+d.updated+' · '+(d.is_today?'refreshes every 60 s when viewing today':'historical day')+' · data stored locally';
    updateNavButtons();
    scheduleRefresh(!!d.is_today);
    if(d.is_today) maybeCelebrate(!!d.goal_reached);
  }}
  function showLoaded(d){{
    applyDay(d);
    if(!d.is_today && !d.total_active_seconds) setHint('No tracked time on '+d.date+'.','');
    else setHint('','');
  }}
  function loadDay(dateStr){{
    if(!dateStr) return Promise.reject(new Error('No date'));
    if(dateStr>todayStr) dateStr=todayStr;
    if(dateStr<minDate) dateStr=minDate;
    return fetch(BASE+'/day?date='+encodeURIComponent(dateStr),{{method:'GET',cache:'no-store'}})
      .then(function(r){{ return r.json().then(function(d){{ return {{ok:r.ok,d:d}}; }}); }})
      .then(function(res){{
        if(!res.ok){{ throw new Error((res.d&&res.d.error)||'Load failed'); }}
        if(TT.days) TT.days[dateStr]=res.d;
        showLoaded(res.d);
      }})
      .catch(function(){{
        var embedded=(TT.days && TT.days[dateStr]) ? TT.days[dateStr] : emptyDay(dateStr);
        showLoaded(embedded);
      }});
  }}
  function scheduleRefresh(on){{
    if(refreshTimer){{ clearInterval(refreshTimer); refreshTimer=null; }}
    if(on){{
      refreshTimer=setInterval(function(){{
        loadDay(viewing).catch(function(){{}});
      }},60000);
    }}
  }}
  function syncDays(){{
    pick.disabled=false;
    canBrowse=true;
    minDate=dates.length ? dates[0] : shiftDate(todayStr, -365);
    pick.min=minDate;
    pick.max=todayStr;
    updateNavButtons();
    setHint('','');
    loadDay(viewing||todayStr);
    fetch(BASE+'/days',{{method:'GET',cache:'no-store'}})
      .then(function(r){{ return r.ok ? r.json() : Promise.reject(); }})
      .then(function(d){{
        if(d && d.dates && d.dates.length){{
          dates=d.dates.slice();
          todayStr=d.today || todayStr;
          minDate=dates[0];
          pick.min=minDate;
          pick.max=todayStr;
          updateNavButtons();
        }}
      }})
      .catch(function(){{ /* embedded history is enough */ }});
  }}

  prevBtn.addEventListener('click',function(){{
    if(!canBrowse) return;
    loadDay(shiftDate(viewing,-1)).catch(function(e){{ setHint(e.message||'Failed','err'); }});
  }});
  nextBtn.addEventListener('click',function(){{
    if(!canBrowse) return;
    loadDay(shiftDate(viewing,1)).catch(function(e){{ setHint(e.message||'Failed','err'); }});
  }});
  todayBtn.addEventListener('click',function(){{
    if(!canBrowse) return;
    loadDay(todayStr).catch(function(e){{ setHint(e.message||'Failed','err'); }});
  }});
  pick.addEventListener('change',function(){{
    var chosen=pick.value;
    if(!chosen) return;
    loadDay(chosen).catch(function(e){{
      setHint(e.message||'Failed','err');
      pick.value=viewing;
    }});
  }});
  pick.addEventListener('click',function(){{
    try {{ if(typeof pick.showPicker==='function') pick.showPicker(); }} catch(e) {{}}
  }});

  function syncFromApi(){{
    fetch(API,{{method:'GET',cache:'no-store'}})
      .then(function(r){{ return r.ok ? r.json() : Promise.reject(); }})
      .then(function(d){{
        if(d && d.notify_every_hours){{
          sel.value=String(d.notify_every_hours);
        }}
      }})
      .catch(function(){{
        setMsg('Tracker API offline — start the tracker to change this setting.','err');
      }});
  }}
  sel.addEventListener('change',function(){{
    var hours=parseInt(sel.value,10);
    setMsg('Saving…','');
    fetch(API,{{
      method:'POST',
      headers:{{'Content-Type':'application/json'}},
      body:JSON.stringify({{notify_every_hours:hours}})
    }})
      .then(function(r){{ return r.json().then(function(d){{ return {{ok:r.ok,d:d}}; }}); }})
      .then(function(res){{
        if(!res.ok){{ throw new Error((res.d&&res.d.error)||'Save failed'); }}
        setMsg('Saved — notify every '+res.d.notify_every_hours+'h of active time.','ok');
      }})
      .catch(function(err){{
        setMsg(err && err.message ? err.message : 'Could not save. Is the tracker running?','err');
      }});
  }});
  syncFromApi();
  syncDays();
  maybeCelebrate(INITIAL_GOAL);
}})();
</script>
</body>
</html>"""
    try:
        SUMMARY_PATH.write_text(content, encoding="utf-8")
        logger.info("Summary written to %s", SUMMARY_PATH)
    except Exception as exc:
        logger.error("Could not write summary HTML: %s", exc)
