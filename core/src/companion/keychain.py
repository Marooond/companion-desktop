"""The Claude API key lives only in the OS keychain (Windows Credential Manager). Never in a file."""

from __future__ import annotations

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

from .appinfo import APP_NAME

_ACCOUNT = "anthropic_api_key"


def get_api_key() -> str | None:
    try:
        return keyring.get_password(APP_NAME, _ACCOUNT)
    except KeyringError:
        return None


def has_api_key() -> bool:
    return bool(get_api_key())


def set_api_key(key: str) -> None:
    """Called only by the setup wizard / Settings window."""
    if not key or not key.strip():
        raise ValueError("empty key")
    keyring.set_password(APP_NAME, _ACCOUNT, key.strip())


def delete_api_key() -> None:
    try:
        keyring.delete_password(APP_NAME, _ACCOUNT)
    except PasswordDeleteError:
        pass


def effective_brain_mode(configured: str) -> str:
    """SPEC Part G: with no key, the app runs router-only whatever the setting says."""
    if configured == "router+claude" and not has_api_key():
        return "router-only"
    return configured
