"""Where user data lives (SPEC Part E). Never inside the repo."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from ..appinfo import APP_NAME


def app_data_dir() -> Path:
    """%APPDATA%\\Companion on Windows. COMPANION_HOME overrides it (used by tests)."""
    override = os.environ.get("COMPANION_HOME")
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / APP_NAME
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP_NAME.lower()
    base.mkdir(parents=True, exist_ok=True)
    return base


def local_data_dir() -> Path:
    """%LOCALAPPDATA%\\Companion: large downloads that belong to this PC and shouldn't roam with the
    user's profile (the optional accent voices). Under COMPANION_HOME it's a folder inside that."""
    override = os.environ.get("COMPANION_HOME")
    if override:
        base = Path(override) / "local"
    elif sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / APP_NAME
    else:
        base = app_data_dir() / "local"
    base.mkdir(parents=True, exist_ok=True)
    return base


def settings_file() -> Path:
    return app_data_dir() / "settings.json"


def logs_dir() -> Path:
    d = app_data_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def defaults_file() -> Path:
    """config/settings.default.json in the repo (core/src/companion/settings -> repo root)."""
    return Path(__file__).resolve().parents[4] / "config" / "settings.default.json"
