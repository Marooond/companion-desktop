"""Runs router results and Claude's plans, keeps the undo log, writes the action log, and refuses
sensitive tools that have no Review-card confirmation token."""

from __future__ import annotations

import threading
from collections import deque
from typing import Any, Callable

from ..router import RouteResult
from ..settings import Settings
from .action_log import ActionLog
from .actions import Actions
from .confirm_gate import ConfirmGate
from .outcome import DONE, FAILED, NEEDS_CLAUDE, REFUSED, Outcome
from .undo_log import UndoLog


class ClaudeNotConnected:
    """The brain when Claude is off (router-only mode, or no API key yet)."""

    def handle(self, route: RouteResult, meta: dict | None = None, ctx: Any = None) -> Outcome:
        if route.reason.startswith("no saved layout"):
            name = route.slots.get("name", "that")
            return Outcome(NEEDS_CLAUDE, f"I don't have a {name} layout yet. Arrange your windows and say "
                                         f"'save this layout as {name}'.", False, detail=f"router: {route.reason}")
        if route.reason == "empty":
            return Outcome(NEEDS_CLAUDE, "I didn't catch anything.", False)
        from ..keychain import has_api_key
        if route.reason == "part not understood" and route.slots.get("unknown"):
            part = route.slots["unknown"]
            how = "Add your API key in Settings → Brain" if not has_api_key() else "Turn Claude on in Settings → Brain"
            return Outcome(NEEDS_CLAUDE, f"I didn't understand “{part}”, so I haven't done any of it. "
                                         f"{how} and Claude can handle the whole thing.", False,
                           detail=f"router: {route.reason}")
        if not has_api_key():
            msg = "That one needs Claude. Add your API key in Settings → Brain to turn it on."
        else:
            msg = "That one needs Claude, which is switched off. Turn it on in Settings → Brain."
        return Outcome(NEEDS_CLAUDE, msg, False, detail=f"router: {route.reason}")


class Executor:
    def __init__(self, platform: Any, settings: Settings, *, gate: ConfirmGate | None = None,
                 undo_log: UndoLog | None = None, action_log: ActionLog | None = None,
                 brain: Any = None, on_event: Callable[[str, str], None] | None = None):
        self.platform = platform
        self.settings = settings
        self.gate = gate or ConfirmGate()
        self.undo_log = undo_log or UndoLog()
        self.log = action_log or ActionLog()
        self._brain = brain                     # fixed brain (tests); otherwise chosen per request
        self._claude = None
        self._offline = ClaudeNotConnected()
        self.on_event = on_event or (lambda kind, data: None)
        self.actions = Actions(platform, settings, on_event)
        self.catalog: Callable[[], Any] = lambda: None   # set by Companion: the router's catalog
        self.recent: deque[str] = deque(maxlen=5)        # last_actions for Claude's context
        self._lock = threading.Lock()  # one command at a time

    @property
    def brain(self):
        """Claude when it's switched on and has a key, else the offline stand-in. Checked per request,
        so saving a key in Settings takes effect at once."""
        if self._brain is not None:
            return self._brain
        from ..keychain import effective_brain_mode
        if effective_brain_mode(self.settings.get("brain.mode") or "router-only") != "router+claude":
            return self._offline
        if self._claude is None:
            from ..brain.claude import ClaudeBrain
            self._claude = ClaudeBrain(self.settings, on_event=lambda kind, data: self.on_event(kind, data))
        return self._claude

    def handle(self, route: RouteResult, meta: dict | None = None, *,
               on_speak: Callable[[str], None] | None = None, extra: dict | None = None) -> Outcome:
        with self._lock:
            if not route.is_action:
                self.actions.context_window = None       # "it" then carries from step to step
                try:
                    out = self.brain.handle(route, meta or {}, self._brain_context(on_speak, extra or {}))
                except Exception as exc:  # whatever happens in there, answer and stay up
                    out = Outcome(FAILED, "Something went wrong talking to Claude. It's been logged.", False, repr(exc))
                if out.undo is not None:
                    self.undo_log.push(out.undo)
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
            if route.is_action:
                self.recent.append(f"{route.intent}: {out.status}, {out.message}")
            return out

    def _brain_context(self, on_speak, extra: dict):
        from ..brain.claude import BrainContext
        return BrainContext(platform=self.platform, run_step=self._run_step, last_actions=list(self.recent),
                            on_speak=on_speak or (lambda text: None), vault_keys=extra.get("vault_keys", []),
                            default_browser=extra.get("default_browser"), pointer=self._pointer_context())

    def _pointer_context(self) -> str:
        try:
            return self.actions.pointer.context()
        except Exception:
            return ""

    def _plan_tools(self):
        from ..brain.tools import PlanTools
        return PlanTools(self.actions, self.settings, self.catalog, undo_last=self.undo_log.undo_last,
                         on_event=self.on_event)

    def _run_step(self, tool: str, args: dict, confirm_token: str | None = None):
        """One step of Claude's plan. Call with the lock held. The gate comes first: a sensitive tool
        without a Review-card token never runs, whatever the plan says."""
        from ..brain.tools import StepResult
        if self.gate.is_sensitive(tool) and not self.gate.consume(confirm_token, tool, args):
            res = StepResult(Outcome(REFUSED, "That needs your confirmation on a Review card first.", False,
                                     detail=f"{tool} refused: no valid confirmation token"))
        else:
            try:
                res = self._plan_tools().run(tool, args)
            except Exception as exc:     # a failed step must never take the app down
                res = StepResult(Outcome(FAILED, "Something went wrong doing that.", False, repr(exc)))
        self._write_log("", tool, args, "tool", res.outcome)
        self.recent.append(f"{tool}: {res.outcome.status}, {res.outcome.message}")
        return res

    def run_tool(self, tool: str, args: dict, confirm_token: str | None = None) -> Outcome:
        """Run one tool outside a plan (Review-card confirmations, tests)."""
        with self._lock:
            return self._run_step(tool, args, confirm_token).outcome

    # ---------------------------------------------------------------- the Review card window
    def review(self, method: str, params: dict) -> tuple[bool, Any, Outcome | None]:
        """A request from the Review card window: (ok, reply data, an outcome to tell the user).
        The bridge only calls this for messages from that window, so a click there is the only way
        a submit token is ever issued."""
        forms = self.actions.forms
        card_id, version = str(params.get("id") or ""), params.get("version")
        with self._lock:
            if method == "get":
                card = forms.card()
                return (True, card, None) if card else (False, {"message": "There's no card to show."}, None)
            if method == "cancel":
                ok = forms.cancel(card_id)
                out = Outcome(DONE, "Cancelled. Nothing was sent.", True) if ok else None
                if ok:
                    self._write_log("", "review.cancel", {}, "review", out)
                return True, None, out
            if method == "reveal":
                value = forms.reveal(card_id, str(params.get("field") or ""))
                return (value is not None), {"value": value} if value is not None else {"message": "Can't show that."}, None
            if method == "apply":
                card, err = forms.apply(card_id, version, params.get("edits") or {}, params.get("ticks") or {})
                return (True, card, None) if card else (False, {"message": err}, None)
            if method == "confirm":
                what, data = forms.confirm_check(card_id, version, params.get("held") is True)
                if what == "changed":
                    return True, {"changed": True, "card": data}, None
                if what == "refused":
                    return False, {"message": data}, None
                token = self.gate.issue("browser.submit", data)      # the Confirm click: the only issuer
                out = self._run_step("browser.submit", data, token).outcome
                self.recent.append(f"review card confirmed: {out.status}, {out.message}")
                return True, {"done": True, "status": out.status}, out
        return False, {"message": f"Unknown request {method!r}."}, None

    def _write_log(self, text: str, intent: str | None, slots: dict, kind: str, out: Outcome) -> None:
        try:
            self.log.write(text=text, kind=kind, intent=intent, slots=slots, status=out.status,
                           message=out.message, verified=out.verified)
        except OSError:
            pass  # logging problems shouldn't block actions
