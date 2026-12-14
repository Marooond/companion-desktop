"""Runs router results (and, later, Claude's plans), keeps the undo log, writes the action log,
and refuses sensitive tools that have no Review-card confirmation token."""

from __future__ import annotations

import threading
from typing import Any, Callable

from ..router import RouteResult
from ..settings import Settings
from .action_log import ActionLog
from .actions import Actions
from .confirm_gate import ConfirmGate
from .outcome import FAILED, NEEDS_CLAUDE, REFUSED, Outcome
from .undo_log import UndoLog


class ClaudeNotConnected:
    """Phase 1 stand-in for the Claude brain (SPEC Part C arrives in a later phase)."""

    def handle(self, route: RouteResult) -> Outcome:
        if route.reason.startswith("no saved layout"):
            name = route.slots.get("name", "that")
            return Outcome(NEEDS_CLAUDE, f"I don't have a {name} layout yet. Arrange your windows and say "
                                         f"'save this layout as {name}'.", False, detail=f"router: {route.reason}")
        if route.reason == "empty":
            return Outcome(NEEDS_CLAUDE, "I didn't catch anything.", False)
        return Outcome(NEEDS_CLAUDE, "I can't do that one yet. It needs Claude, which isn't connected.",
                       False, detail=f"router: {route.reason}")


class Executor:
    def __init__(self, platform: Any, settings: Settings, *, gate: ConfirmGate | None = None,
                 undo_log: UndoLog | None = None, action_log: ActionLog | None = None,
                 brain: Any = None, on_event: Callable[[str, str], None] | None = None):
        self.platform = platform
        self.settings = settings
        self.gate = gate or ConfirmGate()
        self.undo_log = undo_log or UndoLog()
        self.log = action_log or ActionLog()
        self.brain = brain or ClaudeNotConnected()
        self.actions = Actions(platform, settings, on_event)
        self._lock = threading.Lock()  # one command at a time

    def handle(self, route: RouteResult) -> Outcome:
        with self._lock:
            if not route.is_action:
                out = self.brain.handle(route)
            elif route.intent == "undo":
                out = self.undo_log.undo_last()
            else:
                self.actions.context_window = None
                try:
                    out = self.actions.run(route.intent, dict(route.slots))
                except Exception as exc:  # a failed action must never take the app down
                    out = Outcome(FAILED, "Something went wrong doing that.", False, repr(exc))
                if out.undo is not None:
                    self.undo_log.push(out.undo)
            self._write_log(route.text, route.intent, route.slots, route.kind, out)
            return out

    def run_tool(self, tool: str, args: dict, confirm_token: str | None = None) -> Outcome:
        """Entry point for Claude's plans (later phases). Sensitive tools need a card-issued token."""
        with self._lock:
            if self.gate.is_sensitive(tool) and not self.gate.consume(confirm_token, tool, args):
                out = Outcome(REFUSED, "That needs your confirmation on a Review card first.", False,
                              detail=f"{tool} refused: no valid confirmation token")
            else:
                out = Outcome(FAILED, f"'{tool}' isn't available yet.", False)
            self._write_log("", tool, args, "tool", out)
            return out

    def _write_log(self, text: str, intent: str | None, slots: dict, kind: str, out: Outcome) -> None:
        try:
            self.log.write(text=text, kind=kind, intent=intent, slots=slots, status=out.status,
                           message=out.message, verified=out.verified)
        except OSError:
            pass  # logging problems shouldn't block actions
