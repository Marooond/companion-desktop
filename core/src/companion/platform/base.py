"""OS-neutral data types the executor works with. The Windows layer fills these in."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    @property
    def center(self) -> tuple[int, int]:
        return (self.left + self.width // 2, self.top + self.height // 2)

    def contains(self, x: int, y: int) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom


@dataclass(frozen=True)
class Monitor:
    device: str          # e.g. \\.\DISPLAY1
    rect: Rect           # full monitor area (physical pixels)
    work: Rect           # minus taskbar
    primary: bool


def main_monitor(monitors: list[Monitor], saved: str | None = None) -> Monitor | None:
    """The one picked in Settings if it's connected, else Windows' main display."""
    return (next((m for m in monitors if saved and m.device == saved), None)
            or next((m for m in monitors if m.primary), None)
            or min(monitors, key=lambda m: (m.rect.left, m.rect.top), default=None))


def number_monitors(monitors: list[Monitor], saved: str | None = None) -> list[Monitor]:
    """Monitors in the order people count them: 1 is the main screen, then the others from the left.
    So "my second monitor" is never the main one, whichever side it's on. Everything that shows or
    reads a screen number uses this order (the shell's identify screen does the same sum)."""
    main = main_monitor(monitors, saved)
    return sorted(monitors, key=lambda m: (m is not main, m.rect.left, m.rect.top))


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    pid: int
    exe: str             # full path if known
    app_name: str = ""   # matched Start-menu app name, if known

    @property
    def process_name(self) -> str:
        return self.exe.replace("/", "\\").rsplit("\\", 1)[-1].lower()


@dataclass
class MediaState:
    status: str = "none"     # playing | paused | stopped | none
    title: str = ""
    artist: str = ""
    app: str = ""


@dataclass
class FlowResult:
    """Result of a multi-step UI flow (e.g. search YouTube and play)."""
    ok: bool
    message: str
    verified: bool = False
    window: WindowInfo | None = None
    detail: str = ""
    data: dict[str, Any] = field(default_factory=dict)
