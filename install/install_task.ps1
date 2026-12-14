<#
.SYNOPSIS
  Install the Productivity Tracker as a Task Scheduler task that starts at logon.

.DESCRIPTION
  Creates a task named "ProductivityTracker" under the current user account.
  - Trigger: At log on of the current user.
  - Action:  pythonw.exe -m tracker  (working directory = this repo).
  - Settings: restart on failure (up to 3 times), run only when logged on,
              hidden (no console window).

.NOTES
  Run as the user who will use the tracker (no elevation required for
  HKCU-scoped tasks).  Re-running is safe; it replaces any existing task.
#>

param(
    [string]$TrackerDir = (Split-Path -Parent $PSScriptRoot),
    [string]$TaskName   = "ProductivityTracker"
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

Write-Host "Tracker directory : $TrackerDir"
Write-Host "pythonw.exe       : $pythonw"

# Build the task XML ----------------------------------------------------------
$xml = @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Productivity Time Tracker – tracks active laptop time per day.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>$env:USERDOMAIN\$env:USERNAME</UserId>
    </LogonTrigger>
  </Triggers>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>true</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>3</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>$pythonw</Command>
      <Arguments>-m tracker</Arguments>
      <WorkingDirectory>$TrackerDir</WorkingDirectory>
    </Exec>
  </Actions>
  <Principals>
    <Principal id="Author">
      <UserId>$env:USERDOMAIN\$env:USERNAME</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
</Task>
"@

# Register (or replace) the task ---------------------------------------------
$xmlPath = [System.IO.Path]::GetTempFileName() + ".xml"
[System.IO.File]::WriteAllText($xmlPath, $xml, [System.Text.Encoding]::Unicode)

try {
    schtasks /Create /TN $TaskName /XML $xmlPath /F | Out-Null
    Write-Host "Task '$TaskName' registered successfully."
    Write-Host "It will start automatically at next logon."
    Write-Host "To start it now, run:  schtasks /Run /TN $TaskName"
} catch {
    Write-Error "Failed to register task: $_"
} finally {
    Remove-Item $xmlPath -ErrorAction SilentlyContinue
}
