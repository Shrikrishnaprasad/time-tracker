"""
notifier.py – Windows toast notification + HTML summary generation.

Toast strategy:
  1. Try BurntToast (PowerShell module) – supports action buttons natively.
  2. Fall back to native Windows.UI.Notifications via PowerShell – works on
     any modern Windows 10/11 without extra modules.
     The fallback shows the summary but opens the HTML file automatically.

The HTML summary is always written first so the file is available even if
the toast fails.
"""
from __future__ import annotations

import datetime
import html
import logging
import os
import pathlib
import subprocess
import sys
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
    """Write summary.html, open it (only at/after target), and show the toast."""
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
    _show_toast(toast_text, str(SUMMARY_PATH))

    # Open summary on every milestone so the alert is visible even if toast is blocked
    try:
        os.startfile(str(SUMMARY_PATH))
    except Exception as exc:
        logger.warning("Could not open summary file: %s", exc)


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
def _show_toast(body: str, summary_path: str) -> None:
    summary_escaped = summary_path.replace("\\", "\\\\").replace('"', '\\"')
    if _try_burnttoast(body, summary_escaped):
        return
    _try_native_toast(body, summary_escaped)


def _try_burnttoast(body: str, summary_path: str) -> bool:
    """Attempt to show a toast via BurntToast (supports button actions)."""
    # Escape single-quotes for PowerShell string
    body_ps = body.replace("'", "''")
    summary_ps = summary_path.replace("'", "''")

    script = f"""
$ErrorActionPreference = 'Stop'
Import-Module BurntToast -ErrorAction Stop
$button = New-BTButton -Content 'Full summary' -Arguments 'file:///{summary_ps}'
New-BurntToastNotification -Text 'Productivity Tracker', '{body_ps}' -Button $button -AppId '{_APP_ID}'
"""
    return _run_ps(script)


def _try_native_toast(body: str, summary_path: str) -> None:
    """Show a toast via Windows.UI.Notifications (native, no extra modules)."""
    # Build XML – escape body for XML
    body_xml = html.escape(body)
    summary_xml = html.escape(summary_path)

    script = f"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null

$xml = @"
<toast>
  <visual>
    <binding template="ToastGeneric">
      <text>Productivity Tracker</text>
      <text>{body_xml}</text>
    </binding>
  </visual>
  <actions>
    <action content="Full summary" arguments="file:///{summary_xml}" activationType="protocol"/>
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
    total_fmt = format_duration(total_seconds)
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    if not date_label:
        date_label = datetime.date.today().isoformat()

    # Derived values
    target_secs = target_hours * 3600
    progress_pct = min(100, int(total_seconds / target_secs * 100)) if target_secs > 0 else 0
    goal_reached = total_seconds >= target_secs
    start_disp = html.escape(start_time or "—")
    target_left_disp = html.escape("Done!" if goal_reached else (target_left or "—"))
    goal_label = " — goal reached!" if goal_reached else ""

    unprod = {k: v for k, v in (unproductive or {}).items() if v > 0}
    unprod_total = sum(unprod.values())
    unprod_fmt = format_duration(unprod_total)

    # App rows with proportional bars
    ranked = sorted([(a, s) for a, s in app_counts.items() if s > 0], key=lambda x: -x[1])
    max_secs = ranked[0][1] if ranked else 1
    if ranked:
        row_parts = []
        for app_name, secs in ranked:
            bar_w = int(secs / max_secs * 100)
            row_parts.append(
                f'<div class="ar">'
                f'<span class="an">{html.escape(app_name)}</span>'
                f'<span class="ad">{html.escape(format_duration(secs))}</span>'
                f'<div class="abt"><div class="abf" style="width:{bar_w}%"></div></div>'
                f'</div>'
            )
        rows_html = "\n".join(row_parts)
    else:
        rows_html = '<p class="nd">No app data recorded yet.</p>'

    # Unproductive breakdown rows (Idle / Break / Lunch + legacy Locked / Sleep)
    order = ("Idle", "Break", "Lunch", "Locked", "Sleep")
    unprod_ranked = sorted(
        [(k, unprod[k]) for k in order if k in unprod],
        key=lambda x: -x[1],
    )
    unprod_max = unprod_ranked[0][1] if unprod_ranked else 1
    if unprod_ranked:
        u_parts = []
        for label, secs in unprod_ranked:
            bar_w = int(secs / unprod_max * 100)
            u_parts.append(
                f'<div class="ar">'
                f'<span class="an">{html.escape(label)}</span>'
                f'<span class="ad mute">{html.escape(format_duration(secs))}</span>'
                f'<div class="abt"><div class="abf mute" style="width:{bar_w}%"></div></div>'
                f'</div>'
            )
        unprod_rows_html = "\n".join(u_parts)
    else:
        unprod_rows_html = '<p class="nd">No unproductive time recorded yet.</p>'

    content = f"""<!DOCTYPE html>
<html lang="en" data-theme="auto">
<head>
<meta charset="UTF-8">
<meta http-equiv="refresh" content="60">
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
  display:flex; align-items:center; justify-content:space-between;
  margin-bottom: 24px;
}}
.hd h1  {{ font-size:.95rem; font-weight:600; letter-spacing:-.02em; }}
.hd .dt {{ font-size:.72rem; color:var(--tm); margin-top:3px; }}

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
.kl {{ font-size:.67rem; color:var(--tm); margin-top:6px; line-height:1.3; }}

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

/* ── App breakdown ───────────────────────────────────────── */
.apc {{ padding:20px; }}
.apt {{ font-size:.73rem; color:var(--tm); font-weight:500; margin-bottom:14px; }}
.ar  {{
  display:grid; grid-template-columns:1fr auto;
  gap:3px 12px; padding:9px 0;
  border-bottom:1px solid rgba(0,0,0,.06); align-items:center;
}}
[data-theme="dark"] .ar {{ border-bottom-color:rgba(255,255,255,.06); }}
.ar:last-child {{ border-bottom:none; }}
.an {{ font-size:.82rem; font-weight:500; color:var(--tx);
       overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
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

@media (max-width:520px) {{
  .kg {{ grid-template-columns:repeat(2,1fr); }}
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

<div class="wrap">

  <header class="hd">
    <div>
      <h1>Time Tracker</h1>
      <p class="dt">{html.escape(date_label)}</p>
    </div>
    <button class="tb" id="tb" aria-label="Toggle light / dark theme">
      <svg id="i-sun" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><line x1="12" y1="2" x2="12" y2="6"/><line x1="12" y1="18" x2="12" y2="22"/><line x1="4.93" y1="4.93" x2="7.76" y2="7.76"/><line x1="16.24" y1="16.24" x2="19.07" y2="19.07"/><line x1="2" y1="12" x2="6" y2="12"/><line x1="18" y1="12" x2="22" y2="12"/><line x1="4.93" y1="19.07" x2="7.76" y2="16.24"/><line x1="16.24" y1="7.76" x2="19.07" y2="4.93"/></svg>
      <svg id="i-moon" viewBox="0 0 24 24"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>
    </button>
  </header>

  <!-- KPI cards -->
  <div class="kg">
    <div class="kp gl">
      <div class="kv">{html.escape(total_fmt)}</div>
      <div class="kl">Active today</div>
    </div>
    <div class="kp gl">
      <div class="kv">{start_disp}</div>
      <div class="kl">Started</div>
    </div>
    <div class="kp gl hi">
      <div class="kv">{target_left_disp}</div>
      <div class="kl">Left to goal</div>
    </div>
    <div class="kp gl lo">
      <div class="kv">{html.escape(unprod_fmt)}</div>
      <div class="kl">Unproductive</div>
    </div>
  </div>

  <!-- Progress toward daily target -->
  <div class="gl pc">
    <div class="ph">
      <span class="pt">Daily goal &mdash; {target_hours}h</span>
      <span class="pp">{progress_pct}%</span>
    </div>
    <div class="ptr"><div class="pf" style="width:{progress_pct}%"></div></div>
    <p class="ps">{html.escape(total_fmt)} of {target_hours}h{goal_label}</p>
  </div>

  <!-- Per-app breakdown -->
  <div class="gl apc">
    <p class="apt">App breakdown</p>
{rows_html}
  </div>

  <!-- Unproductive breakdown -->
  <div class="gl apc">
    <p class="apt">Unproductive &mdash; {html.escape(unprod_fmt)} total</p>
{unprod_rows_html}
  </div>

  <!-- Notification settings (saved via localhost API on the tracker process) -->
  <div class="gl set">
    <p class="apt">Settings</p>
    <div class="set-row">
      <label for="notify-hours">Notify every</label>
      <select id="notify-hours" aria-label="Notify every N hours of active time">
        {_notify_options_html(notify_every_hours)}
      </select>
    </div>
    <p class="set-msg" id="set-msg">Change applies immediately while the tracker is running.</p>
  </div>

  <p class="ft">Updated {html.escape(now_str)} &middot; refreshes every 60 s &middot; data stored locally</p>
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

  var API='http://127.0.0.1:{int(local_api_port)}/config';
  var sel=document.getElementById('notify-hours');
  var msg=document.getElementById('set-msg');
  function setMsg(text, kind){{
    msg.textContent=text;
    msg.className='set-msg'+(kind?' '+kind:'');
  }}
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
}})();
</script>
</body>
</html>"""
    try:
        SUMMARY_PATH.write_text(content, encoding="utf-8")
        logger.info("Summary written to %s", SUMMARY_PATH)
    except Exception as exc:
        logger.error("Could not write summary HTML: %s", exc)
