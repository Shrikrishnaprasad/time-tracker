# Productivity Time Tracker

A lightweight Windows background app that tracks active laptop time per day and alerts at 8 hours with a per-app summary.

## Features

- Counts **active time** — keyboard/mouse input within 5 minutes counts as active.
- On **lock or sleep**, when you return a popup asks **Break / Lunch / Meeting**.
  - **Meeting** → productive hours · **Break / Lunch** → unproductive.
- Long **Idle** (unlocked, no input; default ≥ 5 min) also prompts on return.
  Short idle stays Idle.
- **Teams calls always count** as active (credited to Microsoft Teams), even when another app is focused, minimised, or the screen is locked. Call start/end is written to `tracker.log`.
- Tracks time **per app** using FileDescription from exe version resources.
- Fires a notification every **N hours** of active time (default **2**, configurable in the summary page) and at the 8 h goal, with toast + summary.
- Writes a local **`summary.html`** (active + unproductive breakdown) that opens with each alert; includes a **Settings** control for the notify interval.
- Runs as a **background process** (no console window) from Windows logon via Task Scheduler.
- Data is kept **100 % locally** — only app names and seconds are stored.
- **Survives restarts and crashes** — at most ~1 minute of data can be lost.

## Requirements

- Windows 10 or 11
- Python 3.9+ (standard library only — no pip packages needed)

## Quick start

```powershell
# 1. Clone / copy the repo
cd D:\TimeTracker

# 2. Test the alert immediately (uses sample data if no real data exists)
python -m tracker --test-alert

# 3. Check today's summary in the terminal
python -m tracker --today

# 4. Open today's summary in the browser
python -m tracker --view

# 5. Create a Desktop shortcut for one-click browser view
powershell -ExecutionPolicy Bypass -File install\create_shortcut.ps1

# 6. Install as a Task Scheduler task (runs at every logon)
powershell -ExecutionPolicy Bypass -File install\install_task.ps1

# 7. Start right now without waiting for a reboot
schtasks /Run /TN ProductivityTracker
```

## Desktop shortcut

Create a Desktop icon that regenerates today's summary and opens it in your default browser (no console window):

```powershell
powershell -ExecutionPolicy Bypass -File install\create_shortcut.ps1
```

Double-click **Productivity Tracker** on the Desktop whenever you want the current view. Data can lag the live tracker by up to about one minute (flush interval).

## CLI reference

| Command | Description |
|---------|-------------|
| `python -m tracker` | Start the background tracker |
| `python -m tracker --today` | Print today's summary to the terminal |
| `python -m tracker --view` | Regenerate and open today's summary in the browser |
| `python -m tracker --export [PATH]` | Export full history to CSV (opens in Excel) |
| `python -m tracker --status` | Check whether the tracker process is running |
| `python -m tracker --test-alert` | Fire a test toast with current (or sample) data |

## Configuration

On first run, `%LOCALAPPDATA%\ProductivityTracker\config.json` is created with defaults:

```json
{
  "poll_interval_seconds": 10,
  "idle_threshold_minutes": 5,
  "day_cutoff_hour": 4,
  "target_hours": 8,
  "notify_every_hours": 2,
  "local_api_port": 18765,
  "hourly_reminders_after_target": true,
  "always_active_apps": ["ms-teams.exe", "Teams.exe"],
  "ignored_processes": ["explorer.exe", "LogonUI.exe", "SearchHost.exe", ...],
  "app_name_overrides": {},
  "top_apps_in_toast": 4,
  "min_app_seconds_in_list": 60,
  "away_prompt_min_seconds": 120,
  "idle_away_prompt_min_seconds": 300,
  "retention_months": 0
}
```

| Key | Meaning |
|-----|---------|
| `poll_interval_seconds` | How often to sample (seconds); lower = more responsive but slightly higher CPU |
| `idle_threshold_minutes` | Keyboard/mouse inactivity time before a tick is considered idle |
| `day_cutoff_hour` | Hour at which a new logical day begins (default 4 AM) |
| `target_hours` | Daily active-time goal |
| `notify_every_hours` | Notify every N hours of active time (default 2 → 2h, 4h, 6h, 8h…). Also editable in the summary page Settings control |
| `local_api_port` | Loopback-only port used by the summary page to save settings (default 18765) |
| `hourly_reminders_after_target` | Legacy flag; milestones use `notify_every_hours` instead |
| `always_active_apps` | Processes that count as active even without keyboard/mouse input |
| `ignored_processes` | Shell/system processes whose time goes to "Other" (hidden from app list) |
| `app_name_overrides` | Map `{"exe.exe": "Display Name"}` for oddly-named apps |
| `top_apps_in_toast` | Number of top apps shown in the toast notification |
| `min_app_seconds_in_list` | Apps with less than this many seconds are merged into "others" |
| `away_prompt_min_seconds` | Min lock/sleep duration before Break/Lunch/Meeting popup (shorter → auto Break) |
| `idle_away_prompt_min_seconds` | Min continuous Idle before return prompts Break/Lunch/Meeting (shorter → stays Idle; default 300 = 5 min) |
| `retention_months` | Delete history older than N months; `0` = keep forever |

## Data directory

All data lives in `%LOCALAPPDATA%\ProductivityTracker\`:

| File | Purpose |
|------|---------|
| `tracker.db` | SQLite database — daily active/unproductive totals and per-app seconds |
| `config.json` | User settings |
| `summary.html` | Full per-app breakdown opened by the alert |
| `tracker.log` | Rotating log (500 KB × 3 backups) |

## Day logic

A "logical day" starts when the first active tick occurs after the 4 AM cutoff.  
Work past midnight, shutdowns, and restarts all stay on the same logical date.  
Example: activity at 2 AM on 12 Dec is logged as 11 Dec.

## Teams detection

1. **Foreground window**: Teams exe is in the foreground.
2. **Microphone registry**: `HKCU\...\CapabilityAccessManager\ConsentStore\microphone`.  
   Both packaged (new Teams) and NonPackaged (classic Teams) are checked.  
   `LastUsedTimeStop == 0` means the mic is currently in use.

## Uninstall

```powershell
# Remove the scheduled task (data is kept by default)
powershell -ExecutionPolicy Bypass -File install\uninstall_task.ps1

# Remove task AND all data
powershell -ExecutionPolicy Bypass -File install\uninstall_task.ps1 -DeleteData
```

## Running tests

```powershell
python -m unittest discover -s tests -v
```

All tests are pure (no Windows APIs) and run on any platform.

## Project structure

```
tracker/
  config.py      # settings, defaults, first-run creation
  day.py         # logical date, 4 AM cutoff, duration formatting
  classifier.py  # pure tick → active/idle + app attribution
  away_prompt.py # Break/Lunch/Meeting popup after lock/sleep
  win_api.py     # ctypes: idle time, foreground window, lock detection
  teams.py       # Teams foreground + mic-in-use registry detection
  appnames.py    # exe → friendly name via version.dll, cache
  storage.py     # WAL SQLite persistence
  notifier.py    # HTML summary + PowerShell toast
  local_api.py   # localhost CORS API for summary Settings
  main.py        # main loop, mutex, flush schedule, alert logic
  cli.py         # --today --export --status --test-alert
tests/
  test_classifier.py
  test_day.py
  test_storage.py
install/
  install_task.ps1
  uninstall_task.ps1
  create_shortcut.ps1
```

## Privacy

Only **app names and seconds** are stored. No window titles, URLs, keystrokes, screenshots, or any cloud uploads.
