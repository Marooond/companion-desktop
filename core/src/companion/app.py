"""Wires settings, router, platform and executor together, and runs all OS work on one worker thread."""

from __future__ import annotations

import queue
import threading
from typing import Callable

from . import timing
from .conversation import Conversation
from .executor import Executor, Outcome
from .router import Catalog, RouteResult, Router
from .router.catalog import AppEntry
from .settings import Settings

Listener = Callable[[str, object], None]


class Companion:
    def __init__(self, settings: Settings | None = None, platform=None):
        self.settings = settings or Settings()
        if platform is None:
            from .platform.windows import WindowsPlatform
            platform = WindowsPlatform(self.settings)
        self.platform = platform
        self.apps: list[AppEntry] = []
        self.router = Router(Catalog(), threshold=float(self.settings.get("router.threshold", 0.85)))
        self.executor = Executor(platform, self.settings, on_event=self._on_event)
        self.executor.catalog = lambda: self.router.catalog
        self._listeners: list[Listener] = []
        self.conversation = Conversation()
        # said the moment Claude's reply has it (the shell bridge sets this when voice is on)
        self.speak_hook: Callable[[str, dict], None] = lambda text, meta: None
        self.refresh_catalog()

    # ---------------------------------------------------------------- setup
    def load_apps(self) -> int:
        self.apps = self.platform.refresh_apps()
        self.refresh_catalog()
        return len(self.apps)

    def refresh_catalog(self) -> None:
        s = self.settings
        self.router.catalog = Catalog.from_apps(
            self.apps,
            layouts=set((s.get("layouts") or {}).keys()),
            monitor_aliases=set((s.get("monitors.aliases") or {}).keys()),
            user_aliases={**(s.get("router.site_aliases") or {}), **(s.get("router.app_aliases") or {})},
        )

    def vocabulary(self) -> list[str]:
        """Names the speech model should expect: what's open now, then your own names for things."""
        s = self.settings
        names = [s.get("assistant.name") or ""]
        try:
            names += [w.app_name for w in self.platform.recent_windows(12) if w.app_name]
        except Exception:
            pass
        names += list((s.get("layouts") or {}).keys()) + list((s.get("monitors.aliases") or {}).keys())
        names += list((s.get("router.app_aliases") or {}).keys()) + list((s.get("router.site_aliases") or {}).keys())
        return [n for n in names if n]

    def subscribe(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def notify(self, kind: str, data) -> None:
        """Tell everyone listening that something changed (e.g. settings saved from Settings)."""
        self._on_event(kind, data)

    def _on_event(self, kind: str, data) -> None:
        if kind == "settings":
            self.refresh_catalog()
        for fn in self._listeners:
            fn(kind, data)

    # ---------------------------------------------------------------- commands
    def route(self, text: str) -> RouteResult:
        return self.router.route(text)

    def handle(self, text: str, dry_run: bool = False, meta: dict | None = None) -> tuple[RouteResult, Outcome | None]:
        meta = meta or {}
        r = self.route(text)
        if dry_run:
            return r, None
        if not r.is_action:
            meta["conversation"] = self.conversation.as_context()   # the turns before this one
        self.conversation.add_user(text, r.intent if r.is_action else None, meta.get("input_mode", "text"))
        trace = meta.get("trace") or timing.Trace(meta.get("input_mode", "text"))
        timing.activate(trace)
        trace.mark("action_start")
        try:
            if r.is_action:
                out = self.executor.handle(r, meta)
            else:
                out = self.executor.handle(r, meta, on_speak=lambda said: self.speak_hook(said, meta),
                                           extra=self._brain_extra())
        finally:
            timing.activate(None)
        trace.mark("done")
        timing.write(trace, intent=r.intent if r.is_action else None, status=out.status, verified=out.verified)
        self.conversation.add_assistant(out.message, out.status)
        return r, out

    def _brain_extra(self) -> dict:
        """Context only the app knows: the names (never values) of saved details, the browser."""
        extra: dict = {}
        try:
            from .vault import Vault
            extra["vault_keys"] = Vault.default().field_names()
        except Exception:
            extra["vault_keys"] = []
        try:
            from .settings_service import used_browser
            extra["default_browser"] = used_browser(self.settings.get("apps.browser"))
        except Exception:
            pass
        return extra


class Worker:
    """Single background thread for every OS call (COM/UI Automation like one consistent thread)."""

    def __init__(self, companion: Companion, on_result: Callable[[str, object], None]):
        self.companion = companion
        self.on_result = on_result
        self._q: queue.Queue = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="companion-worker", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def submit(self, kind: str, payload=None) -> None:
        self._q.put((kind, payload))

    def _run(self) -> None:
        try:
            from .platform.windows import init_thread
            init_thread()
        except ImportError:
            pass
        while True:
            kind, payload = self._q.get()
            try:
                if kind == "load_apps":
                    self.on_result("apps_loaded", self.companion.load_apps())
                elif kind == "command":
                    text, dry, meta = payload if len(payload) == 3 else (*payload, {})
                    route, out = self.companion.handle(text, dry_run=dry, meta=meta)
                    self.on_result("result", (route, out, meta))
                elif kind == "review":       # the Review card window (UI Automation: this thread)
                    method, params, rid = payload
                    if method == "close":
                        card = self.companion.executor.actions.forms.pending
                        ok, data, out = self.companion.executor.review("cancel", {"id": card.id if card else ""})
                    else:
                        ok, data, out = self.companion.executor.review(method, params)
                    if out is not None:
                        self.companion.conversation.add_assistant(out.message, out.status)
                    self.on_result("review", (rid, ok, data, out))
                elif kind == "stop":
                    return
            except Exception as exc:  # keep the worker alive whatever happens
                self.on_result("error", repr(exc))
