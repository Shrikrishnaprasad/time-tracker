"""
config.py – Load, validate and persist tracker configuration.

On first run creates config.json in DATA_DIR with defaults.
Access settings via the module-level `cfg` dict after calling load().
"""
from __future__ import annotations

import json
import logging
import os
import pathlib
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Data directory
# ---------------------------------------------------------------------------
DATA_DIR = pathlib.Path(os.environ.get("LOCALAPPDATA", "~")) / "ProductivityTracker"

DEFAULTS: dict[str, Any] = {
    "poll_interval_seconds": 10,
    "idle_threshold_minutes": 5,
    "day_cutoff_hour": 4,
    "target_hours": 8,
    "hourly_reminders_after_target": True,
    "notify_every_hours": 2,
    "local_api_port": 18765,
    "always_active_apps": ["ms-teams.exe", "Teams.exe"],
    "ignored_processes": [
        "explorer.exe",
        "LogonUI.exe",
        "SearchHost.exe",
        "ShellExperienceHost.exe",
        "StartMenuExperienceHost.exe",
        "TextInputHost.exe",
        "LockApp.exe",
    ],
    "app_name_overrides": {},
    "top_apps_in_toast": 4,
    "min_app_seconds_in_list": 60,
    "away_prompt_min_seconds": 120,
    # Min continuous Idle (unlocked, no input) before return prompts
    # Break/Lunch/Meeting. Shorter idle stays Idle. Default 5 minutes.
    "idle_away_prompt_min_seconds": 300,
    "retention_months": 0,
}

# Keys written to disk (exclude derived *_lower lists)
_PERSIST_KEYS = (
    "poll_interval_seconds",
    "idle_threshold_minutes",
    "day_cutoff_hour",
    "target_hours",
    "hourly_reminders_after_target",
    "notify_every_hours",
    "local_api_port",
    "always_active_apps",
    "ignored_processes",
    "app_name_overrides",
    "top_apps_in_toast",
    "min_app_seconds_in_list",
    "away_prompt_min_seconds",
    "idle_away_prompt_min_seconds",
    "retention_months",
)

_config_path: pathlib.Path | None = None
cfg: dict[str, Any] = {}


def _ensure_data_dir() -> pathlib.Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return DATA_DIR


def load(config_path: pathlib.Path | None = None) -> dict[str, Any]:
    """Load config from disk (or create with defaults if missing).

    Returns the config dict and also stores it in module-level ``cfg``.
    """
    global _config_path, cfg

    _ensure_data_dir()
    path = config_path or (DATA_DIR / "config.json")
    _config_path = path

    if not path.exists():
        _write_defaults(path)
        logger.info("Created default config at %s", path)

    try:
        raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Could not read config (%s); using defaults.", exc)
        raw = {}

    # Merge: defaults first, then anything the user set
    merged: dict[str, Any] = {**DEFAULTS, **raw}
    _validate(merged)
    cfg = merged
    return cfg


def _write_defaults(path: pathlib.Path) -> None:
    path.write_text(json.dumps(DEFAULTS, indent=2), encoding="utf-8")


def _validate(c: dict[str, Any]) -> None:
    """Clamp or fix obviously bad values in-place."""
    c["poll_interval_seconds"] = max(1, int(c.get("poll_interval_seconds", 10)))
    c["idle_threshold_minutes"] = max(1, int(c.get("idle_threshold_minutes", 5)))
    c["day_cutoff_hour"] = max(0, min(11, int(c.get("day_cutoff_hour", 4))))
    c["target_hours"] = max(1, int(c.get("target_hours", 8)))
    c["notify_every_hours"] = max(1, int(c.get("notify_every_hours", 2)))
    c["local_api_port"] = max(1024, min(65535, int(c.get("local_api_port", 18765))))
    c["top_apps_in_toast"] = max(1, int(c.get("top_apps_in_toast", 4)))
    c["min_app_seconds_in_list"] = max(0, int(c.get("min_app_seconds_in_list", 60)))
    c["away_prompt_min_seconds"] = max(0, int(c.get("away_prompt_min_seconds", 120)))
    c["idle_away_prompt_min_seconds"] = max(
        0, int(c.get("idle_away_prompt_min_seconds", 300))
    )
    if not isinstance(c.get("always_active_apps"), list):
        c["always_active_apps"] = DEFAULTS["always_active_apps"]
    if not isinstance(c.get("ignored_processes"), list):
        c["ignored_processes"] = DEFAULTS["ignored_processes"]
    if not isinstance(c.get("app_name_overrides"), dict):
        c["app_name_overrides"] = {}
    # Normalise always_active_apps to lower case for comparison
    c["always_active_apps_lower"] = [
        x.lower() for x in c["always_active_apps"]
    ]
    c["ignored_processes_lower"] = [
        x.lower() for x in c["ignored_processes"]
    ]


def save(updates: dict[str, Any] | None = None) -> dict[str, Any]:
    """Merge optional updates into ``cfg``, validate, and write config.json.

    Returns the updated ``cfg``. Raises ``RuntimeError`` if load() was never called.
    """
    global cfg

    if _config_path is None:
        raise RuntimeError("config.load() must be called before save()")

    if updates:
        cfg.update(updates)
    _validate(cfg)

    payload = {k: cfg[k] for k in _PERSIST_KEYS if k in cfg}
    _config_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    logger.info("Config saved to %s", _config_path)
    return cfg
