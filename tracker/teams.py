"""
teams.py – Microsoft Teams presence detection.

Two checks:
1. teams_is_foreground()  – Teams exe is the current foreground window.
2. teams_mic_active()     – Teams is using the microphone right now
                            (indicates an active call or meeting, even if
                            the window is minimised or the screen is locked).

Microphone detection reads the Windows CapabilityAccessManager consent store
in the registry.  LastUsedTimeStop == 0 means the app still holds the mic.

Both packaged (new Teams / MSTeams package) and NonPackaged (classic Teams)
are checked.
"""
from __future__ import annotations

import logging
import os
import winreg
from typing import Optional

from tracker import win_api

logger = logging.getLogger(__name__)

# Registry root for microphone consent store
_MIC_BASE = (
    r"Software\Microsoft\Windows\CurrentVersion"
    r"\CapabilityAccessManager\ConsentStore\microphone"
)

# Exe names that belong to Teams (lower-case)
TEAMS_EXES = frozenset(["ms-teams.exe", "teams.exe"])


# ---------------------------------------------------------------------------
# Foreground check
# ---------------------------------------------------------------------------
def teams_is_foreground() -> bool:
    """True if a Teams process is the current foreground window."""
    _, path = win_api.foreground_info()
    if not path:
        return False
    return os.path.basename(path).lower() in TEAMS_EXES


# ---------------------------------------------------------------------------
# Microphone / call detection via registry
# ---------------------------------------------------------------------------
def teams_mic_active() -> bool:
    """True if Teams currently holds the microphone (LastUsedTimeStop == 0).

    Checks both the packaged (new Teams) and NonPackaged (classic Teams)
    sub-keys under the microphone consent store.
    """
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _MIC_BASE) as base:
            return _check_packaged(base) or _check_nonpackaged(base)
    except FileNotFoundError:
        return False
    except Exception as exc:
        logger.debug("teams_mic_active registry error: %s", exc)
        return False


def _check_packaged(base_key) -> bool:
    """Scan top-level sub-keys for the MSTeams package."""
    try:
        i = 0
        while True:
            try:
                sub_name = winreg.EnumKey(base_key, i)
            except OSError:
                break
            # Match the new Teams package name (contains "MSTeams" or "Teams")
            if "msteams" in sub_name.lower() or (
                "teams" in sub_name.lower() and "nonpackaged" not in sub_name.lower()
            ):
                try:
                    with winreg.OpenKey(base_key, sub_name) as sub:
                        if _last_used_stop_is_zero(sub):
                            return True
                except Exception:
                    pass
            i += 1
    except Exception as exc:
        logger.debug("_check_packaged: %s", exc)
    return False


def _check_nonpackaged(base_key) -> bool:
    """Check the NonPackaged sub-key for classic Teams."""
    try:
        with winreg.OpenKey(base_key, "NonPackaged") as np:
            i = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(np, i)
                except OSError:
                    break
                if "teams" in sub_name.lower():
                    try:
                        with winreg.OpenKey(np, sub_name) as sub:
                            if _last_used_stop_is_zero(sub):
                                return True
                    except Exception:
                        pass
                i += 1
    except FileNotFoundError:
        pass
    except Exception as exc:
        logger.debug("_check_nonpackaged: %s", exc)
    return False


def _last_used_stop_is_zero(key) -> bool:
    """Return True if LastUsedTimeStop is present and equals 0."""
    try:
        value, _ = winreg.QueryValueEx(key, "LastUsedTimeStop")
        return int(value) == 0
    except FileNotFoundError:
        return False
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Combined helper used by the main loop
# ---------------------------------------------------------------------------
def snapshot_teams(always_active_exes_lower: frozenset[str]) -> tuple[bool, bool]:
    """Return (is_foreground, mic_active).

    ``always_active_exes_lower`` is the config list; we check it here as well
    so that if someone adds another exe to always-active it also registers.
    """
    foreground = teams_is_foreground()

    # Also treat any always-active-app-in-foreground as "teams foreground"
    # (config might list additional meeting apps)
    if not foreground:
        _, path = win_api.foreground_info()
        if path:
            exe = os.path.basename(path).lower()
            foreground = exe in always_active_exes_lower

    mic = teams_mic_active()
    return foreground, mic
