from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

DONE = "done"
FAILED = "failed"
REFUSED = "refused"
NEEDS_CLAUDE = "needs_claude"
NEEDS_ATTENTION = "needs_attention"   # the user has to do something (e.g. a save dialog)
NEEDS_CONFIRMATION = "needs_confirmation"


@dataclass
class UndoStep:
    description: str                      # "move VS Code back"
    run: Callable[[], "Outcome"]


@dataclass
class Outcome:
    status: str
    message: str                          # short, speakable
    verified: bool = False
    detail: str = ""                      # longer text for the overlay / test box
    undo: UndoStep | None = field(default=None, repr=False)
    chat: bool = False                    # an answer, not an action: nothing to verify
    spoken: bool = False                  # already said while it streamed in

    @property
    def ok(self) -> bool:
        return self.status == DONE


def done(message: str, verified: bool = True, undo: UndoStep | None = None, detail: str = "") -> Outcome:
    return Outcome(DONE, message, verified, detail, undo)


def failed(message: str, detail: str = "") -> Outcome:
    return Outcome(FAILED, message, False, detail)
