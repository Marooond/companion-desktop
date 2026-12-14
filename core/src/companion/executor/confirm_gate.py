"""Confirmation tokens: the code-level guarantee behind Review & Confirm cards (SPEC Part D note 1).

A token is issued only when the user clicks Confirm on a Review card. It is bound to the exact
tool and arguments shown on the card, expires quickly and works once. The executor refuses any
sensitive tool call without one, whatever Claude or the router asked for.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from dataclasses import dataclass

# Tools that can never run without a confirmation token.
SENSITIVE_TOOLS = frozenset({
    "email.send", "message.send", "form.submit", "browser.submit", "payment.pay", "purchase.place",
    "booking.place", "file.delete", "file.overwrite", "file.share", "shell.run_elevated",
    "app.install", "app.uninstall", "settings.security", "vault.save",
})

TOKEN_TTL_SECONDS = 120


def _digest(tool: str, args: dict) -> str:
    blob = json.dumps({"tool": tool, "args": args}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


@dataclass
class _Grant:
    digest: str
    expires: float


class ConfirmGate:
    def __init__(self, clock=time.monotonic):
        self._grants: dict[str, _Grant] = {}
        self._lock = threading.Lock()
        self._clock = clock

    @staticmethod
    def is_sensitive(tool: str) -> bool:
        return tool in SENSITIVE_TOOLS

    def issue(self, tool: str, args: dict) -> str:
        """Call ONLY from the Review card's Confirm click handler."""
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._grants[token] = _Grant(_digest(tool, args), self._clock() + TOKEN_TTL_SECONDS)
        return token

    def consume(self, token: str | None, tool: str, args: dict) -> bool:
        """True once, for the exact tool+args the token was issued for, before it expires."""
        if not token:
            return False
        with self._lock:
            grant = self._grants.pop(token, None)
        if grant is None or self._clock() > grant.expires:
            return False
        return secrets.compare_digest(grant.digest, _digest(tool, args))
