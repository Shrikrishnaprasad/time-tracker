"""
away_prompt.py – Ask the user how to categorize lock/sleep away time.

Shows a topmost WinForms dialog via PowerShell with Break / Lunch / Meeting / Idle.
Defaults to Break if the dialog is closed or fails.
"""
from __future__ import annotations

import logging
import subprocess
from typing import Literal

from tracker.day import format_duration

logger = logging.getLogger(__name__)

AwayChoice = Literal["Break", "Lunch", "Meeting", "Idle"]

CHOICE_BREAK: AwayChoice = "Break"
CHOICE_LUNCH: AwayChoice = "Lunch"
CHOICE_MEETING: AwayChoice = "Meeting"
CHOICE_IDLE: AwayChoice = "Idle"
DEFAULT_CHOICE: AwayChoice = CHOICE_BREAK

_VALID = {CHOICE_BREAK, CHOICE_LUNCH, CHOICE_MEETING, CHOICE_IDLE}


def ask_away_reason(away_seconds: int) -> AwayChoice:
    """Show a modal popup and return Break, Lunch, Meeting, or Idle."""
    if away_seconds <= 0:
        return DEFAULT_CHOICE

    duration = format_duration(away_seconds)
    choice = _ask_via_powershell(duration)
    if choice in _VALID:
        logger.info("Away %ds categorized as %s", away_seconds, choice)
        return choice  # type: ignore[return-value]

    logger.info(
        "Away prompt failed or dismissed; defaulting to %s (%ds)",
        DEFAULT_CHOICE,
        away_seconds,
    )
    return DEFAULT_CHOICE


def _ask_via_powershell(duration: str) -> str | None:
    # Escape single quotes for PowerShell single-quoted strings
    duration_ps = duration.replace("'", "''")
    script = f"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$script:choice = '{DEFAULT_CHOICE}'
$form = New-Object System.Windows.Forms.Form
$form.Text = 'Productivity Tracker'
$form.ClientSize = New-Object System.Drawing.Size(460, 150)
$form.StartPosition = 'CenterScreen'
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.MinimizeBox = $false
$form.TopMost = $true
$form.ShowInTaskbar = $true

$label = New-Object System.Windows.Forms.Label
$label.Text = "You were away for {duration_ps}.`r`nWhat was it?"
$label.Location = New-Object System.Drawing.Point(20, 18)
$label.Size = New-Object System.Drawing.Size(420, 48)
$label.Font = New-Object System.Drawing.Font('Segoe UI', 10)
$form.Controls.Add($label)

$btnBreak = New-Object System.Windows.Forms.Button
$btnBreak.Text = 'Break'
$btnBreak.Location = New-Object System.Drawing.Point(20, 80)
$btnBreak.Size = New-Object System.Drawing.Size(100, 36)
$btnBreak.Add_Click({{ $script:choice = 'Break'; $form.Close() }})
$form.Controls.Add($btnBreak)

$btnLunch = New-Object System.Windows.Forms.Button
$btnLunch.Text = 'Lunch'
$btnLunch.Location = New-Object System.Drawing.Point(130, 80)
$btnLunch.Size = New-Object System.Drawing.Size(100, 36)
$btnLunch.Add_Click({{ $script:choice = 'Lunch'; $form.Close() }})
$form.Controls.Add($btnLunch)

$btnMeeting = New-Object System.Windows.Forms.Button
$btnMeeting.Text = 'Meeting'
$btnMeeting.Location = New-Object System.Drawing.Point(240, 80)
$btnMeeting.Size = New-Object System.Drawing.Size(100, 36)
$btnMeeting.Add_Click({{ $script:choice = 'Meeting'; $form.Close() }})
$form.Controls.Add($btnMeeting)

$btnIdle = New-Object System.Windows.Forms.Button
$btnIdle.Text = 'Idle'
$btnIdle.Location = New-Object System.Drawing.Point(350, 80)
$btnIdle.Size = New-Object System.Drawing.Size(100, 36)
$btnIdle.Add_Click({{ $script:choice = 'Idle'; $form.Close() }})
$form.Controls.Add($btnIdle)

$form.AcceptButton = $btnBreak
[void]$form.ShowDialog()
Write-Output $script:choice
"""
    try:
        # Do not use -NonInteractive — the WinForms dialog needs a UI session.
        result = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                script,
            ],
            capture_output=True,
            timeout=3600,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode != 0:
            err = (result.stderr or "").strip()
            logger.warning("Away prompt PowerShell failed: %s", err)
            return None
        out = (result.stdout or "").strip().splitlines()
        return out[-1].strip() if out else None
    except Exception as exc:
        logger.warning("Away prompt failed: %s", exc)
        return None
