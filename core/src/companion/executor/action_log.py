"""Local action log (app-data/logs). Secrets, emails and long numbers are redacted before writing."""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

from ..settings.paths import logs_dir

_REDACTIONS = [
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}"), "[REDACTED_KEY]"),
    (re.compile(r"\b(?:sk|pk|rk|ghp|gho|ghs|xox[abprs])[-_][A-Za-z0-9_\-]{16,}"), "[REDACTED_KEY]"),
    (re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"), "[EMAIL]"),
    (re.compile(r"\b(?:\d[ \-]?){12,18}\d\b"), "[NUMBER]"),      # card-like
    (re.compile(r"\b\d{9,}\b"), "[NUMBER]"),                      # phone / ID numbers
]


def redact(value: Any) -> Any:
    if isinstance(value, str):
        for pattern, repl in _REDACTIONS:
            value = pattern.sub(repl, value)
        return value
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value


class ActionLog:
    def __init__(self, directory: Path | None = None):
        self._dir = directory
        self._lock = threading.Lock()

    def write(self, **entry: Any) -> None:
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **redact(entry)}
        directory = self._dir or logs_dir()
        path = directory / f"actions-{time.strftime('%Y-%m')}.jsonl"
        line = json.dumps(entry, default=str, ensure_ascii=False)
        with self._lock, path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
