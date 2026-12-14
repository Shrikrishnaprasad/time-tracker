<#
.SYNOPSIS
  Remove the Productivity Tracker Task Scheduler task and optionally its data.

.PARAMETER KeepData
  If specified, the data directory (%LOCALAPPDATA%\ProductivityTracker) is kept.
  By default the data directory is NOT deleted (data is preserved).
#>

param(
    [string]$TaskName = "ProductivityTracker",
    [switch]$DeleteData
)

# Stop and delete the scheduled task -----------------------------------------
$existing = schtasks /Query /TN $TaskName 2>&1
if ($LASTEXITCODE -eq 0) {
    schtasks /End  /TN $TaskName 2>&1 | Out-Null
    schtasks /Delete /TN $TaskName /F | Out-Null
    Write-Host "Task '$TaskName' removed."
} else {
    Write-Host "Task '$TaskName' not found (already removed or never installed)."
}

# Optionally remove data ------------------------------------------------------
if ($DeleteData) {
    $dataDir = Join-Path $env:LOCALAPPDATA "ProductivityTracker"
    if (Test-Path $dataDir) {
        Remove-Item $dataDir -Recurse -Force
        Write-Host "Data directory removed: $dataDir"
    }
} else {
    $dataDir = Join-Path $env:LOCALAPPDATA "ProductivityTracker"
    Write-Host "Data preserved at: $dataDir"
    Write-Host "Run with -DeleteData to remove it."
}
