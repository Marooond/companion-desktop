"""Claude's reply (SPEC Part C §9): one JSON object with speak, display, status, plan and escalate."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

STATUSES = ("done", "in_progress", "needs_confirmation", "needs_clarification", "needs_observation", "failed")
MAX_STEPS = 12
MAX_SPEAK = 300


class ReplyError(ValueError):
    pass


@dataclass
class Step:
    tool: str
    args: dict = field(default_factory=dict)


@dataclass
class Reply:
    speak: str = ""
    display: str = ""
    status: str = "done"
    plan: list[Step] = field(default_factory=list)
    escalate: bool = False
    dropped_steps: int = 0          # malformed steps we couldn't use

    @property
    def text(self) -> str:
        """What to show and say when nothing better is available."""
        return self.speak or first_line(self.display)


def first_line(markdown: str) -> str:
    for line in (markdown or "").splitlines():
        line = plain(line)
        if line:
            return line
    return ""


def plain(markdown: str) -> str:
    """Markdown -> the plain text the message box shows."""
    text = re.sub(r"^\s{0,3}#{1,6}\s*", "", markdown)
    text = re.sub(r"^\s*[-*+]\s+", "• ", text)
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1 (\2)", text)
    return text.strip()


def plain_block(markdown: str, max_lines: int = 8) -> str:
    lines = [plain(line) for line in (markdown or "").splitlines()]
    lines = [line for line in lines if line]
    return "\n".join(lines[:max_lines])


def _strip_fences(text: str) -> str:
    text = text.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    return m.group(1) if m else text


def parse(text: str) -> Reply:
    raw = _strip_fences(text or "")
    if not raw:
        raise ReplyError("empty reply")
    start, end = raw.find("{"), raw.rfind("}")
    if start == -1:
        # it answered in prose: still a usable answer, with nothing to run
        return Reply(speak=first_line(raw)[:MAX_SPEAK], display=raw, status="done")
    if end <= start:
        raise ReplyError("cut-off reply")
    try:
        data = json.loads(raw[start:end + 1])
    except json.JSONDecodeError as exc:
        raise ReplyError(f"not valid JSON: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise ReplyError("reply isn't an object")

    status = data.get("status") if data.get("status") in STATUSES else "done"
    steps, dropped = [], 0
    for item in data.get("plan") or []:
        tool = item.get("tool") if isinstance(item, dict) else None
        args = item.get("args", {}) if isinstance(item, dict) else None
        if isinstance(tool, str) and tool.strip() and isinstance(args, dict):
            steps.append(Step(tool.strip(), args))
        else:
            dropped += 1
    if len(steps) > MAX_STEPS:
        dropped += len(steps) - MAX_STEPS
        steps = steps[:MAX_STEPS]
    speak = data.get("speak") if isinstance(data.get("speak"), str) else ""
    display = data.get("display") if isinstance(data.get("display"), str) else ""
    return Reply(speak=speak.strip()[:MAX_SPEAK], display=display.strip(), status=status, plan=steps,
                 escalate=data.get("escalate") is True, dropped_steps=dropped)


_SPEAK_FIRST = re.compile(r'^\s*(?:```(?:json)?\s*)?\{\s*"speak"\s*:\s*"((?:[^"\\]|\\.)*)"', re.S)


class SpeakWatcher:
    """Finds `speak` in a reply that's still streaming, so it can be said before the rest arrives
    (SPEC Part D, builder note 6). Works when `speak` is the first key, as the prompt asks."""

    def __init__(self):
        self.buffer = ""
        self.found: str | None = None

    def new_block(self) -> None:
        """A new text block began (after a web search, say): the reply's JSON may start here."""
        if self.found is None:
            self.buffer = ""

    def feed(self, delta: str) -> str | None:
        """Returns the speak text once, the moment it's complete."""
        if self.found is not None:
            return None
        self.buffer += delta
        m = _SPEAK_FIRST.match(self.buffer)
        if not m:
            return None
        try:
            self.found = json.loads(f'"{m.group(1)}"').strip()[:MAX_SPEAK]
        except json.JSONDecodeError:
            self.found = ""
        return self.found or None
