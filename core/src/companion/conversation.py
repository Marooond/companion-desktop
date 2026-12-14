"""Rolling conversation memory: the last few turns, so follow-ups ("no, the other one") make sense.

Kept in memory only. It goes to Claude as <conversation> (SPEC Part C §1) once Claude is connected.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from .executor.action_log import redact


@dataclass
class Turn:
    role: str                    # "user" | "assistant"
    text: str
    intent: str | None = None
    status: str | None = None
    input_mode: str = "text"
    at: float = field(default_factory=time.time)


class Conversation:
    def __init__(self, max_turns: int = 12, expire_seconds: float = 900):
        self.max_turns = max_turns
        self.expire_seconds = expire_seconds
        self._turns: list[Turn] = []
        self._lock = threading.Lock()

    def add_user(self, text: str, intent: str | None = None, input_mode: str = "text") -> None:
        self._add(Turn("user", text, intent, None, input_mode))

    def add_assistant(self, text: str, status: str | None = None) -> None:
        self._add(Turn("assistant", text, None, status))

    def _add(self, turn: Turn) -> None:
        with self._lock:
            self._turns.append(turn)
            self._turns = self._turns[-self.max_turns:]

    def recent(self) -> list[Turn]:
        cutoff = time.time() - self.expire_seconds
        with self._lock:
            # a long pause starts a new conversation
            self._turns = [t for t in self._turns if t.at >= cutoff]
            return list(self._turns)

    def clear(self) -> None:
        with self._lock:
            self._turns.clear()

    def as_context(self) -> str:
        lines = []
        for t in self.recent():
            who = "User" if t.role == "user" else "You"
            extra = f" [{t.intent}]" if t.intent else f" [{t.status}]" if t.status else ""
            lines.append(f"{who}: {redact(t.text)}{extra}")
        return "\n".join(lines)
