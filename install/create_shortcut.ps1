<#
.SYNOPSIS
  Create a Desktop shortcut that opens today's Productivity Tracker summary in the browser.

.DESCRIPTION
  Creates "Productivity Tracker.lnk" on the current user's Desktop.
  Double-clicking runs:  pythonw.exe -m tracker --view
  which regenerates summary.html from the latest DB data and opens it.

.NOTES
  Re-running is safe; it replaces any existing shortcut with the same name.
#>

param(
    [string]$TrackerDir = (Split-Path -Parent $PSScriptRoot),
    [string]$ShortcutName = "Productivity Tracker.lnk"
)

# Locate pythonw.exe next to the python.exe that is currently in PATH.
$pythonCmd = Get-Command python -ErrorAction SilentlyContinue
$python = if ($pythonCmd) { $pythonCmd.Source } else { $null }
if (-not $python) {
    Write-Error "python.exe not found in PATH. Install Python 3 and add it to PATH first."
    exit 1
}
$pythonw = Join-Path (Split-Path $python) "pythonw.exe"
if (-not (Test-Path $pythonw)) {
    Write-Warning "pythonw.exe not found next to python.exe; falling back to python.exe (a console window may flash briefly)."
    $pythonw = $python
}

$desktop = [Environment]::GetFolderPath("Desktop")
$shortcutPath = Join-Path $desktop $ShortcutName

Write-Host "Tracker directory : $TrackerDir"
Write-Host "pythonw.exe       : $pythonw"
Write-Host "Shortcut          : $shortcutPath"

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $pythonw
$shortcut.Arguments = "-m tracker --view"
$shortcut.WorkingDirectory = $TrackerDir
$shortcut.WindowStyle = 7   # Minimized — hides any brief window flash
$shortcut.Description = "Open today's Productivity Tracker summary in the browser"
# Clock icon from shell32.dll
$shortcut.IconLocation = "$env:SystemRoot\System32\shell32.dll,167"
$shortcut.Save()

Write-Host ""
Write-Host "Done. Double-click '$ShortcutName' on the Desktop to open today's summary."
