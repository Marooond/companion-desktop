"""The personal details vault (SPEC Part E, screen 11): details for filling in forms.

Stored encrypted in vault.enc in the app-data folder (never in the project folder). The encryption
key lives in the OS keychain (Windows Credential Manager), so the file alone is useless. Only the
Settings window reads or writes the values; the rest of the app, and Claude, only ever see which
fields are filled in (`field_names()`), never the values.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from cryptography.fernet import Fernet, InvalidToken

from .appinfo import APP_NAME
from .settings.paths import app_data_dir

FIELDS = (
    ("full_name", "Full name"),
    ("preferred_name", "Preferred name"),
    ("email", "Email"),
    ("email_alt", "Other email"),
    ("phone", "Phone"),
    ("address_line1", "Address line 1"),
    ("address_line2", "Address line 2"),
    ("city", "Town or city"),
    ("postcode", "Postcode"),
    ("country", "Country"),
    ("date_of_birth", "Date of birth"),
    ("student_id", "Student ID"),
)
FIELD_KEYS = {k for k, _ in FIELDS}
MAX_CUSTOM = 20
MAX_LEN = 200


class VaultError(RuntimeError):
    pass


class KeyStore(Protocol):
    def get(self) -> str | None: ...
    def set(self, key: str) -> None: ...
    def delete(self) -> None: ...


class KeyringStore:
    """The vault key in Windows Credential Manager."""
    ACCOUNT = "vault_key"

    def get(self) -> str | None:
        import keyring
        try:
            return keyring.get_password(APP_NAME, self.ACCOUNT)
        except Exception:
            return None

    def set(self, key: str) -> None:
        import keyring
        keyring.set_password(APP_NAME, self.ACCOUNT, key)

    def delete(self) -> None:
        import keyring
        from keyring.errors import PasswordDeleteError
        try:
            keyring.delete_password(APP_NAME, self.ACCOUNT)
        except PasswordDeleteError:
            pass


@dataclass
class Vault:
    path: Path
    keys: KeyStore

    @classmethod
    def default(cls) -> "Vault":
        return cls(app_data_dir() / "vault.enc", KeyringStore())

    # ---------------------------------------------------------------- read
    def load(self) -> dict:
        """{"fields": {key: value}, "custom": [{"label", "value"}]}. Empty if there's no vault yet."""
        if not self.path.exists():
            return {"fields": {}, "custom": []}
        key = self.keys.get()
        if not key:
            raise VaultError("The vault's key is missing from Windows Credential Manager, so it can't be "
                             "opened. You can clear the vault and fill it in again.")
        try:
            data = json.loads(Fernet(key.encode()).decrypt(self.path.read_bytes()))
        except (InvalidToken, ValueError) as exc:
            raise VaultError("The vault couldn't be decrypted. You can clear it and fill it in again.") from exc
        return {"fields": dict(data.get("fields") or {}), "custom": list(data.get("custom") or [])}

    def field_names(self) -> list[str]:
        """Which details are filled in: all the rest of the app may know."""
        try:
            data = self.load()
        except VaultError:
            return []
        names = [k for k, _ in FIELDS if data["fields"].get(k)]
        return names + [c["label"] for c in data["custom"] if c.get("value")]

    # ---------------------------------------------------------------- write
    def save(self, fields: dict, custom: list) -> None:
        clean = {}
        for k, v in (fields or {}).items():
            if k not in FIELD_KEYS:
                raise VaultError(f"'{k}' isn't a vault field.")
            v = str(v or "").strip()
            if len(v) > MAX_LEN:
                raise VaultError(f"{dict(FIELDS)[k]} is too long.")
            if v:
                clean[k] = v
        extra = []
        for item in (custom or [])[:MAX_CUSTOM + 1]:
            label, value = str(item.get("label") or "").strip(), str(item.get("value") or "").strip()
            if not label and not value:
                continue
            if not label:
                raise VaultError("Each extra detail needs a name.")
            if len(label) > 40 or len(value) > MAX_LEN:
                raise VaultError(f"'{label[:40]}' is too long.")
            extra.append({"label": label, "value": value})
        if len(extra) > MAX_CUSTOM:
            raise VaultError(f"Up to {MAX_CUSTOM} extra details.")

        key = self.keys.get()
        if not key or not self.path.exists():
            key = Fernet.generate_key().decode()   # a fresh vault gets a fresh key
            self.keys.set(key)
        token = Fernet(key.encode()).encrypt(json.dumps({"version": 1, "fields": clean, "custom": extra}).encode())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(token)
        os.replace(tmp, self.path)

    def clear(self) -> None:
        """Delete the vault file and its key."""
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
        self.keys.delete()
