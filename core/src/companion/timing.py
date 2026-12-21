"""Where the time goes between speaking and acting: one line per command in logs/timing-YYYY-MM.jsonl.

A Trace starts when you press the shortcut (or send typed text) and is marked as the command moves
along. Marks are milliseconds from the start; the first mark of each name wins:

  mic_open       the microphone is recording
  speech_start   the first moment counted as speech
  speech_end     the last moment counted as speech
  transcript     the words are known
  action_start   the executor begins the action
  action_sent    the first call that changes something on the PC (a launch, a move, a key press)
  done           the action finished and was checked

What was said is never written here, only the intent.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from .settings.paths import logs_dir

_current: "Trace | None" = None      # the command being run (the executor runs one at a time)
_write_lock = threading.Lock()


class Trace:
    def __init__(self, source: str = "text", clock=time.perf_counter):
        self._clock = clock
        self.source = source
        self.t0 = clock()
        self.marks: dict[str, float] = {}
        self.info: dict[str, Any] = {}

    def now(self) -> float:
        return self._clock()

    def mark(self, name: str, at: float | None = None) -> None:
        self.marks.setdefault(name, round(((self._clock() if at is None else at) - self.t0) * 1000, 1))

    def between(self, a: str, b: str) -> float | None:
        if a not in self.marks or b not in self.marks:
            return None
        return round(self.marks[b] - self.marks[a], 1)

    def summary(self) -> dict[str, float]:
        """The numbers that matter. Typed commands count from when they were sent."""
        acted = "action_sent" if "action_sent" in self.marks else "action_start"
        begin = "speech_end" if "speech_end" in self.marks else None
        out = {}
        for name, end in (("to_transcript", "transcript"), ("to_action", acted), ("to_done", "done")):
            ms = self.between(begin, end) if begin else self.marks.get(end)
            if ms is not None:
                out[name] = ms
        return out


def activate(trace: Trace | None) -> None:
    global _current
    _current = trace


def sent() -> None:
    """The platform layer is about to change something on the PC."""
    if _current is not None:
        _current.mark("action_sent")


def write(trace: Trace, directory: Path | None = None, **extra: Any) -> dict:
    entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "source": trace.source, **trace.info, **extra,
             "ms": trace.marks, "after_speech_ms" if "speech_end" in trace.marks else "after_send_ms": trace.summary()}
    path = (directory or logs_dir()) / f"timing-{time.strftime('%Y-%m')}.jsonl"
    try:
        with _write_lock, path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, default=str) + "\n")
    except OSError:
        pass                         # never let a full disk or a locked file stop a command
    return entry
