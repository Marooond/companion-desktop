"""settings.json in the app-data folder, layered over the repo's safe defaults.

Locked settings (SPEC Part C §10, Part E) can only be changed from the Settings window,
never by voice, the router or Claude.
"""

from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path
from typing import Any

from .paths import defaults_file, settings_file

LOCKED_PREFIXES = ("safety.", "vault.", "privacy.", "brain.api_key", "brain.monthly_cap")

# Who is asking for a change. Only the Settings window (a human clicking) may touch locked keys.
SOURCE_SETTINGS_UI = "settings_ui"


class LockedSettingError(PermissionError):
    def __init__(self, key: str):
        super().__init__(f"'{key}' is locked. Change it in Settings.")
        self.key = key


def is_locked(key: str) -> bool:
    return any(key == p.rstrip(".") or key.startswith(p) for p in LOCKED_PREFIXES)


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _overrides(defaults: dict, data: dict) -> dict:
    """Only what differs from the defaults, so a later change to a default still reaches you."""
    out: dict = {}
    for k, v in data.items():
        if isinstance(v, dict) and isinstance(defaults.get(k), dict):
            sub = _overrides(defaults[k], v)
            if sub:
                out[k] = sub
        elif k not in defaults or defaults[k] != v:
            out[k] = copy.deepcopy(v)
    return out


def reply_mode(settings) -> str:
    """voice (speaks replies to what you said), text (never speaks) or both (speaks, and answers also go
    on the card)."""
    mode = str(settings.get("voice.reply") or "voice")
    return mode if mode in ("voice", "text", "both") else "voice"


def migrate(user: dict) -> bool:
    """Bring an older settings.json up to date. Returns True if anything changed.
    - voice.text_only and voice.speak_replies became voice.reply (voice, text or both): text-only, or
      replies not spoken, is "text"."""
    voice = user.get("voice")
    if not isinstance(voice, dict) or not ({"text_only", "speak_replies"} & voice.keys()):
        return False
    text_only = voice.pop("text_only", False) is True
    unspoken = voice.pop("speak_replies", True) is False
    if (text_only or unspoken) and "reply" not in voice:
        voice["reply"] = "text"
    return True


class Settings:
    def __init__(self, path: Path | None = None, defaults_path: Path | None = None):
        self.path = path or settings_file()
        self._defaults_path = defaults_path or defaults_file()
        self._lock = threading.RLock()
        self.data: dict = {}
        self.reload()

    def reload(self) -> None:
        with self._lock:
            defaults = json.loads(self._defaults_path.read_text(encoding="utf-8"))
            self._defaults = defaults
            user = {}
            if self.path.exists():
                try:
                    user = json.loads(self.path.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    # keep the broken file for the user to inspect; run on defaults
                    self.path.replace(self.path.with_suffix(".broken.json"))
            changed = migrate(user)
            self.data = _deep_merge(defaults, user)
            if changed:
                self._save()

    def get(self, key: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return copy.deepcopy(node)

    def update(self, changes: dict[str, Any], source: str) -> dict[str, Any]:
        """Apply dotted-key changes. Returns the previous values (for undo)."""
        for key in changes:
            if is_locked(key) and source != SOURCE_SETTINGS_UI:
                raise LockedSettingError(key)
        with self._lock:
            previous = {k: self.get(k) for k in changes}
            for key, value in changes.items():
                node = self.data
                parts = key.split(".")
                for part in parts[:-1]:
                    node = node.setdefault(part, {})
                if value is None and parts[-1] in node and key.startswith("layouts."):
                    del node[parts[-1]]
                else:
                    node[parts[-1]] = copy.deepcopy(value)
            self._save()
            return previous

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(_overrides(self._defaults, self.data), indent=2), encoding="utf-8")
        os.replace(tmp, self.path)
