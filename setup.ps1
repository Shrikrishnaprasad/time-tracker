<#
.SYNOPSIS
  One-click setup for Productivity Time Tracker.
  Double-click this file (or right-click → Run with PowerShell).
#>

$ErrorActionPreference = 'Stop'
$TrackerDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$TaskName   = "ProductivityTracker"

Write-Host ""
Write-Host "==========================================" -ForegroundColor Cyan
Write-Host "   Productivity Time Tracker – Setup      " -ForegroundColor Cyan
Write-Host "==========================================" -ForegroundColor Cyan
Write-Host ""

# ---------------------------------------------------------------------------
# Step 1: Check Python
# ---------------------------------------------------------------------------
Write-Host "[1/3] Checking Python..." -ForegroundColor Yellow

$pythonCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pythonCmd) {
    Write-Host ""
    Write-Host "  Python not found!" -ForegroundColor Red
    Write-Host "  Please install Python 3 from https://python.org/downloads"
    Write-Host "  Make sure to tick 'Add Python to PATH' during installation."
    Write-Host ""
    Read-Host "Press Enter to exit"
    exit 1
}

$pyVersion = & python --version 2>&1
Write-Host "  Found: $pyVersion" -ForegroundColor Green

# ---------------------------------------------------------------------------
# Step 2: Register Task Scheduler entry
# ---------------------------------------------------------------------------
Write-Host ""
Write-Host "[2/3] Installing Task Scheduler entry..." -ForegroundColor Yellow

$installScript = Join-Path $TrackerDir "install\install_task.ps1"
& powershell.exe -ExecutionPolicy Bypass -File $installScript -TrackerDir $TrackerDir

# ---------------------------------------------------------------------------
# Step 3: Start the tracker now
# ---------------------------------------------------------------------------
Write-Host ""
Write-Host "[3/3] Starting tracker..." -ForegroundColor Yellow

schtasks /Run /TN $TaskName | Out-Null
Start-Sleep -Seconds 2

# Verify it is running via the named mutex
$mutexCheck = & python -c "
import ctypes
h = ctypes.windll.kernel32.OpenMutexW(0x00100000, False, 'Global\\\\ProductivityTracker_SingleInstance')
print('RUNNING' if h else 'NOT_RUNNING')
if h: ctypes.windll.kernel32.CloseHandle(h)
" 2>&1

# ---------------------------------------------------------------------------
# Done
# ---------------------------------------------------------------------------
Write-Host ""
Write-Host "==========================================" -ForegroundColor Cyan
if ($mutexCheck -match "RUNNING") {
    Write-Host "  Setup complete! Tracker is RUNNING.     " -ForegroundColor Green
} else {
    Write-Host "  Setup complete! Tracker will start      " -ForegroundColor Green
    Write-Host "  automatically at next logon.            " -ForegroundColor Green
}
Write-Host "==========================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "  - Tracks active time daily (idle excluded)"
Write-Host "  - Alerts at 8 hours with per-app summary"
Write-Host "  - Auto-starts at every Windows logon"
Write-Host ""
Write-Host "  CLI commands (run from $TrackerDir):"
Write-Host "    python -m tracker --today       show today's summary"
Write-Host "    python -m tracker --test-alert  preview the 8h notification"
Write-Host "    python -m tracker --status      check if tracker is running"
Write-Host ""

Read-Host "Press Enter to close"
