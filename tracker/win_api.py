"""
win_api.py – Low-level Windows API wrappers (ctypes only, no third-party libs).

Provides:
  idle_seconds()         – seconds since last keyboard/mouse activity
  foreground_info()      – (pid, exe_path) of the current foreground window
  is_screen_locked()     – True if the workstation is locked
  process_path(pid)      – full path of a running process by PID
  get_tick_count_ms()    – raw GetTickCount64 for gap detection
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import logging
import os
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# ctypes handles
# ---------------------------------------------------------------------------
_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32
_psapi = ctypes.windll.psapi

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
MAX_PATH = 260


# ---------------------------------------------------------------------------
# Structures
# ---------------------------------------------------------------------------
class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.wintypes.UINT),
        ("dwTime", ctypes.wintypes.DWORD),
    ]


# ---------------------------------------------------------------------------
# Idle time
# ---------------------------------------------------------------------------
def idle_seconds() -> float:
    """Return the number of seconds since the last keyboard or mouse input."""
    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not _user32.GetLastInputInfo(ctypes.byref(lii)):
        logger.debug("GetLastInputInfo failed")
        return 0.0
    tick_now = _kernel32.GetTickCount64()
    elapsed_ms = tick_now - lii.dwTime
    # GetTickCount64 wraps every ~49.7 days; handle negative diff gracefully
    if elapsed_ms < 0:
        elapsed_ms = 0
    return elapsed_ms / 1000.0


# ---------------------------------------------------------------------------
# Foreground window → PID → exe path
# ---------------------------------------------------------------------------
def foreground_info() -> Tuple[Optional[int], Optional[str]]:
    """Return (pid, exe_path) for the foreground window process.

    Returns (None, None) on failure.
    """
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return None, None

    pid = ctypes.wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return None, None

    path = process_path(pid.value)
    return pid.value, path


def process_path(pid: int) -> Optional[str]:
    """Return the full exe path of a process by PID, or None on access denied."""
    hproc = _kernel32.OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION, False, pid
    )
    if not hproc:
        return None
    try:
        buf = ctypes.create_unicode_buffer(MAX_PATH * 2)
        size = ctypes.wintypes.DWORD(MAX_PATH * 2)
        ok = _kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size))
        if ok:
            return buf.value
        return None
    finally:
        _kernel32.CloseHandle(hproc)


# ---------------------------------------------------------------------------
# Screen-locked detection
# ---------------------------------------------------------------------------
def is_screen_locked(*, assume_locked_if_no_foreground: bool = False) -> bool:
    """Return True if the workstation is currently locked.

    Strategy 1: OpenInputDesktop – fails or non-"Default" name while locked.
    Strategy 2: foreground window belongs to LogonUI / LockApp.
    Strategy 3: no foreground window at all (common on Win+L from the
                session desktop). Only used when
                ``assume_locked_if_no_foreground`` is True so brief hwnd=0
                blips during active use are ignored.
    """
    # Strategy 1: OpenInputDesktop
    try:
        hdesk = _user32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_READOBJECTS
        if not hdesk:
            return True
        # Get the desktop name
        name_buf = ctypes.create_unicode_buffer(256)
        _user32.GetUserObjectInformationW(
            hdesk, 2, name_buf, ctypes.sizeof(name_buf), None  # UOI_NAME = 2
        )
        _user32.CloseDesktop(hdesk)
        desktop_name = name_buf.value.lower()
        # "default" = interactive; "winlogon" = lock screen
        if desktop_name and desktop_name != "default":
            return True
    except Exception as exc:
        logger.debug("is_screen_locked Strategy 1 failed: %s", exc)

    # Strategy 2 / 3: foreground heuristics
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        # Typical while locked; only trust when caller says we're already idle
        return bool(assume_locked_if_no_foreground)

    pid = ctypes.wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value:
        path = process_path(pid.value)
        if path:
            exe = os.path.basename(path).lower()
            if exe in ("logonui.exe", "lockapp.exe"):
                return True
    return False


# ---------------------------------------------------------------------------
# Misc helpers
# ---------------------------------------------------------------------------
def get_tick_count_ms() -> int:
    return _kernel32.GetTickCount64()
