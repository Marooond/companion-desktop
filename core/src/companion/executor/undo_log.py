"""In-memory undo stack ("undo that"). Window handles etc. don't survive a restart, so it isn't saved."""

from __future__ import annotations

import threading
from collections import deque

from .outcome import FAILED, Outcome, UndoStep

MAX_UNDO = 30


class UndoLog:
    def __init__(self, max_entries: int = MAX_UNDO):
        self._steps: deque[UndoStep] = deque(maxlen=max_entries)
        self._lock = threading.Lock()

    def push(self, step: UndoStep) -> None:
        with self._lock:
            self._steps.append(step)

    def peek(self) -> UndoStep | None:
        with self._lock:
            return self._steps[-1] if self._steps else None

    def __len__(self) -> int:
        return len(self._steps)

    def undo_last(self) -> Outcome:
        with self._lock:
            step = self._steps.pop() if self._steps else None
        if step is None:
            return Outcome("done", "Nothing to undo.", True)
        try:
            out = step.run()
        except Exception as exc:  # undo must never crash the app
            return Outcome(FAILED, f"Couldn't {step.description}.", False, repr(exc))
        out.undo = None  # undoing an undo isn't supported (yet)
        return out
