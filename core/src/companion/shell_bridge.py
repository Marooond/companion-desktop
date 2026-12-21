"""The core as a background process for the overlay shell (Tauri).

The shell starts `companion core` and talks to it with one JSON object per line:
  shell -> core  {"cmd": ...}   hello, sync, text, talk, stop_speaking, undo, set {changes}, quit,
                                rpc {id, method, params}, settings_closed,
                                review {id, method, params}, review_closed,
                                card {id, method, params}
  core -> shell  {"ev": ...}    ready, apps, state, level, transcript, routed, reply_partial, outcome,
                                notice, timer, settings, open_settings, type, error, researching,
                                reply {id, ok, result|error}, review_open, review_closed,
                                card_open, card_image, card_proof
The shell adds "from": <window label> to every message, and delivers an event that has "to" only to
that window. `rpc` (Settings' requests, including locked settings) is accepted only from the
Settings window, and `review` (the Review card's Confirm, Cancel, Edit and reveal) only from the
Review card window: a click there is the only thing that can send a form. `card` (reading a card,
opening its link or a source, copying it) is accepted only from the card window.
When the shell goes away its end of stdin closes and the core exits.
"""

from __future__ import annotations

import json
import os
import queue
import re
import sys
import threading
from typing import Any, Callable

from .app import Companion, Worker
from .timing import Trace
from .keychain import effective_brain_mode
from .executor.outcome import DONE
from .router import RouteResult
from .settings import reply_mode
from .settings_service import SettingsService

SETTINGS_WINDOW = "settings"
REVIEW_WINDOW = "review"
REVIEW_METHODS = ("get", "apply", "confirm", "cancel", "reveal")
CARD_WINDOW = "card"
CARD_METHODS = ("get", "open", "copy")
CARD_AFTER_CHARS = 160          # text reply mode: an answer longer than this goes on the card

# intent -> orb shape while it runs (SPEC Part H3); "check" is shown by the shell once verified
SHAPES = {"media": "play", "play_youtube": "play", "play_spotify": "play", "play_default": "play",
          "quick_search": "search"}

# settings the overlay needs to draw itself
UI_KEYS = ("orb", "message_box", "performance.mode", "voice.reply", "assistant.push_to_talk",
           "assistant.type_hotkey")

# what the overlay may change by itself (a drag, a menu toggle). Everything else goes through Settings.
OVERLAY_WRITABLE = ("orb.position", "orb.free_position", "voice.reply")


def short_line(text: str, words: int = 15) -> str:
    """The first sentence, at most `words` words: what's said aloud when the rest is on the card."""
    first = re.split(r"(?<=[.!?])\s", " ".join(str(text or "").split()), maxsplit=1)[0]
    parts = first.split()
    return first if len(parts) <= words else " ".join(parts[:words]).rstrip(",;:") + "…"


def shape_for(route: RouteResult) -> str:
    if route.intent == "sequence":
        steps = route.slots.get("steps") or []
        return next((SHAPES[s["intent"]] for s in steps if s.get("intent") in SHAPES), "orb")
    return SHAPES.get(route.intent or "", "orb")


def ui_settings(settings) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in UI_KEYS:
        node = out
        parts = key.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = settings.get(key)
    return out


class Bridge:
    def __init__(self, companion: Companion, send: Callable[[dict], None], voice: bool = True):
        self.c = companion
        self.send = send
        self.shell_pid: int | None = None
        self.worker = Worker(companion, self._on_result)
        companion.subscribe(self._on_event)
        companion.speak_hook = self._speak_early
        self.voice = None
        self._want_voice = voice
        self.type_hotkey = None
        self.helper_server = None
        self.hotkeys_paused = False
        self._stopped = threading.Event()
        self._ready = False
        self.settings_service = SettingsService(self)
        # Settings' requests run one at a time, in order, off the stdin thread (some take a second)
        self._rpc_q: queue.Queue = queue.Queue()
        threading.Thread(target=self._rpc_loop, name="settings-rpc", daemon=True).start()

    # ---------------------------------------------------------------- lifecycle
    def start(self) -> None:
        self.worker.start()
        self.worker.submit("load_apps")
        self._start_browser_helper()
        if self._want_voice:
            self._start_voice()
        if self._want_voice:          # --no-voice also means no global hotkeys at all
            self._start_type_hotkey()
        self._ready = True
        self._send_ready()

    def _send_ready(self) -> None:
        self.send({"ev": "ready", "settings": ui_settings(self.c.settings),
                   "brain": effective_brain_mode(self.c.settings.get("brain.mode")),
                   "talk_hotkey": self.voice.hotkey_label if self.voice else None,
                   "type_hotkey": self.type_hotkey.combo if self.type_hotkey else None,
                   "voice": self.voice is not None,
                   "setup_needed": not self.c.settings.get("setup.completed")})
        if self.voice and self.voice.state != "idle":
            self.send({"ev": "state", "state": self.voice.state})

    def _start_browser_helper(self) -> None:
        """Listen for the browser helper (it connects when Chrome or Edge has the extension loaded)."""
        serve = getattr(self.c.platform, "serve_browser_helper", None)
        if serve is None:
            return
        try:
            self.helper_server = serve(self.c.executor.actions.helper.attach)
        except Exception as exc:          # browsing still works through UI Automation
            print(f"browser helper pipe unavailable: {exc!r}", file=sys.stderr, flush=True)

    def shutdown(self) -> None:
        if self._stopped.is_set():
            return
        self._stopped.set()
        if self.helper_server is not None:
            self.helper_server.stop()
            self.c.executor.actions.helper.close()
        if self.voice:
            self.voice.stop()
        if self.type_hotkey:
            self.type_hotkey.stop()
        self._rpc_q.put(None)
        self.worker.submit("stop")

    def _start_voice(self) -> None:
        try:
            from .voice.controller import VoiceController
        except Exception as exc:   # missing audio stack: typing still works
            self.send({"ev": "notice", "text": f"Voice is unavailable: {exc}"})
            return
        self.voice = VoiceController(
            self.c, self._submit,
            on_state=lambda s: self.send({"ev": "state", "state": s}),
            on_transcript=lambda t, conf: self.send({"ev": "transcript", "text": t, "confidence": round(conf, 2)}),
            on_level=lambda v: self.send({"ev": "level", "v": round(float(v), 2)}),
            on_notice=lambda m: self.send({"ev": "notice", "text": m}))
        self.voice.start()

    def _start_type_hotkey(self) -> None:
        combo = self.c.settings.get("assistant.type_hotkey")
        if not combo:
            return
        try:
            from .voice.hotkey import GlobalHotkey, HotkeyError
            hk = GlobalHotkey(combo, self._type_mode)
            hk.start()
            self.type_hotkey = hk
        except HotkeyError as exc:
            self.send({"ev": "notice", "text": str(exc)})
        except Exception as exc:
            self.send({"ev": "notice", "text": f"Couldn't set up the typing shortcut: {exc}"})

    def restart_type_hotkey(self) -> None:
        if self.type_hotkey:
            self.type_hotkey.stop()
            self.type_hotkey.join()
            self.type_hotkey = None
        if self._want_voice and not self.hotkeys_paused:
            self._start_type_hotkey()

    def pause_hotkeys(self, paused: bool) -> None:
        """Settings is recording a shortcut: let go of ours so the keys reach it, then take them back."""
        if paused == self.hotkeys_paused:
            return
        self.hotkeys_paused = paused
        self.restart_type_hotkey()
        if self.voice:
            self.voice.pause_hotkey(paused)

    def submit_text(self, text: str) -> None:
        if self.voice:
            self.voice.tts.stop()        # typing over a reply cuts it off
        self._submit(text, {"input_mode": "text"})

    def _rpc_loop(self) -> None:
        while True:
            item = self._rpc_q.get()
            if item is None:
                return
            method, params, reply = item
            try:
                self.settings_service.call(method, params, reply)
            except Exception as exc:     # never let one bad request stop Settings working
                print(f"settings rpc {method} failed: {exc!r}", file=sys.stderr, flush=True)
                reply(False, {"message": "Something went wrong. It's been logged."})

    def _type_mode(self) -> None:
        # the hotkey press is our input event, so we may hand the foreground to the shell
        try:
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(self.shell_pid or -1)
        except Exception:
            pass
        self.send({"ev": "type"})

    # ---------------------------------------------------------------- shell -> core
    def handle(self, msg: dict) -> None:
        cmd = msg.get("cmd")
        if cmd == "hello":
            pid = msg.get("pid")
            if isinstance(pid, int):
                self.shell_pid = pid
                try:
                    from .platform.windows import win32
                    win32.OWN_PIDS.add(pid)      # "this" never means the overlay itself
                except ImportError:
                    pass
        elif cmd == "sync":
            if self._ready:               # a page loaded after we started: send it what it missed
                self._send_ready()
        elif cmd == "text":
            text = str(msg.get("text") or "").strip()
            if text:
                self.submit_text(text)
        elif cmd == "talk":
            if self.voice:
                self.voice.trigger("orb")
            else:
                self.send({"ev": "notice", "text": "Voice is unavailable, but you can type."})
        elif cmd == "stop_speaking":
            if self.voice:
                self.voice.tts.stop()
        elif cmd == "undo":
            self._submit("undo", {"input_mode": "text"})
        elif cmd == "set":
            changes = msg.get("changes")
            if not isinstance(changes, dict) or not changes:
                self.send({"ev": "error", "text": "Nothing to change."})
                return
            refused = [k for k in changes if k not in OVERLAY_WRITABLE]
            if refused:
                self.send({"ev": "error", "text": f"The overlay can't change {', '.join(refused)}."})
                return
            self.c.settings.update(changes, source="overlay")    # all at once: one save, one redraw
            self._on_event("settings", next(iter(changes)))
        elif cmd == "rpc":
            sender, rid = msg.get("from"), msg.get("id")
            if sender != SETTINGS_WINDOW:
                # only a person using the Settings window may change settings this way
                self.send({"ev": "reply", "to": sender, "id": rid, "ok": False,
                           "error": {"message": "Only the Settings window can do that."}})
                return

            def reply(ok: bool, data) -> None:
                self.send({"ev": "reply", "to": SETTINGS_WINDOW, "id": rid, "ok": ok,
                           ("result" if ok else "error"): data})
            self._rpc_q.put((str(msg.get("method") or ""), msg.get("params") or {}, reply))
        elif cmd == "settings_closed":
            if msg.get("from") == SETTINGS_WINDOW:
                self._rpc_q.put(("close", {}, lambda ok, data: None))
        elif cmd == "review":
            sender, rid = msg.get("from"), msg.get("id")
            method = str(msg.get("method") or "")
            if sender != REVIEW_WINDOW or method not in REVIEW_METHODS:
                # Claude, a web page or the overlay can't confirm a card: only a click in its window
                self.send({"ev": "reply", "to": sender, "id": rid, "ok": False,
                           "error": {"message": "Only the Review card can do that."}})
                return
            params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            self.worker.submit("review", (method, params, rid))
        elif cmd == "review_closed":
            if msg.get("from") == REVIEW_WINDOW:      # the card's window was closed: same as Cancel
                self.worker.submit("review", ("close", {}, None))
        elif cmd == "card":
            self._card(msg)
        elif cmd == "quit":
            self.shutdown()
        else:
            self.send({"ev": "error", "text": f"Unknown command: {cmd!r}"})

    def _card(self, msg: dict) -> None:
        """The card window's requests: read a card, open its link, copy it. Only that window may."""
        sender, rid = msg.get("from"), msg.get("id")
        method = str(msg.get("method") or "")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        def reply(ok: bool, data) -> None:
            self.send({"ev": "reply", "to": sender, "id": rid, "ok": ok, ("result" if ok else "error"): data})
        if sender != CARD_WINDOW or method not in CARD_METHODS:
            reply(False, {"message": "Only the card can do that."})
            return
        cards = self.c.executor.actions.cards
        ident = params.get("id") if isinstance(params.get("id"), int) else None
        if method == "get":
            step = params.get("step") if isinstance(params.get("step"), int) else 0
            got = cards.get(ident, step)
            reply(True, dict(got, look=ui_settings(self.c.settings)["message_box"]) if got else None)
            return
        item = params.get("item") if isinstance(params.get("item"), int) else None
        source = params.get("source") if isinstance(params.get("source"), int) else None

        def run() -> None:              # opening a browser takes a moment: not on the stdin thread
            out = cards.open(ident, item, source) if method == "open" else cards.copy(ident)
            reply(out.status == DONE, {"message": out.message})
        threading.Thread(target=run, name="card-" + method, daemon=True).start()

    def _submit(self, text: str, meta: dict) -> None:
        meta.setdefault("trace", Trace(meta.get("input_mode", "text")))
        route = self.c.route(text)
        self.send({"ev": "routed", "text": text, "intent": route.intent if route.is_action else None,
                   "shape": shape_for(route) if route.is_action else "orb",
                   "input_mode": meta.get("input_mode", "text")})
        meta = dict(meta, card_before=self._cards().latest_id())     # did this turn put a card up?
        self.worker.submit("command", (text, False, meta))

    def _cards(self):
        return self.c.executor.actions.cards

    def _answer_card(self, route: RouteResult, out, meta: dict) -> bool:
        """Whether this turn's answer is on the card. Claude may have put one up itself; otherwise, in
        text and both reply modes, an answer (not an action) goes on one: always in both, and in text
        when it's longer than the message box holds comfortably."""
        cards = self._cards()
        if cards.latest_id() != meta.get("card_before"):
            return True
        mode = reply_mode(self.c.settings)
        if route.is_action or not out.chat or out.status != DONE or mode == "voice":
            return False
        text = (out.detail or out.message or "").strip()
        if mode == "text" and len(text) <= CARD_AFTER_CHARS:
            return False
        return cards.show_text(text).status == DONE

    # ---------------------------------------------------------------- core -> shell
    def _on_result(self, kind: str, data) -> None:
        if kind == "apps_loaded":
            self.send({"ev": "apps", "count": data})
        elif kind == "result":
            route, out, meta = data
            if out is None:
                return
            self.send({"ev": "outcome", "status": out.status, "message": out.message, "verified": out.verified,
                       "intent": route.intent if route.is_action else None, "chat": out.chat,
                       "display": out.detail if not route.is_action else "",
                       "input_mode": meta.get("input_mode", "text")})
            on_card = self._answer_card(route, out, meta)
            if self.voice:      # the detail is on the card: say one short line
                self.voice.on_outcome(route, out, dict(meta, say=short_line(out.message)) if on_card else meta)
        elif kind == "review":
            rid, ok, data, out = data
            if rid is not None:
                self.send({"ev": "reply", "to": REVIEW_WINDOW, "id": rid, "ok": ok,
                           ("result" if ok else "error"): data})
            if out is not None:
                self.send({"ev": "outcome", "status": out.status, "message": out.message, "verified": out.verified,
                           "intent": "review", "chat": False, "display": out.detail, "input_mode": "text"})
                if self.voice and self.c.settings.get("voice.reply") != "text":
                    self.voice.say(out.message)
        elif kind == "error":
            self.send({"ev": "error", "text": "Something went wrong running that. It's been logged."})
            print(f"worker error: {data}", file=sys.stderr, flush=True)

    def _speak_early(self, text: str, meta: dict) -> None:
        """Claude's `speak` arrived before the rest of its reply: show it, and say it if we'd speak."""
        self.send({"ev": "reply_partial", "text": text})
        if self.voice and self.voice.should_speak(meta):
            self.voice.tts.speak(text)

    def _on_event(self, kind: str, data) -> None:
        if kind == "settings_changes":           # Claude changed settings: apply them like Settings does
            self.settings_service._apply(dict(data or {}))
            return
        if kind == "open_settings":
            self.send({"ev": "open_settings", "section": data or ""})
            return
        if kind == "notice":
            self.send({"ev": "notice", "text": str(data)})
            return
        if kind in ("review_open", "review_closed"):    # no card data here: the card window asks for it
            self.send({"ev": kind})
            return
        if kind == "card_open":                         # small: the shell opens the window, which asks for it
            self.send({"ev": "card_open", "id": data})
            return
        if kind in ("card_image", "card_proof"):        # pictures arriving: only the card hears them
            self.send({"ev": kind, "to": CARD_WINDOW, **dict(data or {})})
            return
        if kind == "browser_helper":                    # a browser's helper connected or went away
            self.send({"ev": "browser_helper", "to": "settings", "status": data})
            return
        if kind == "researching":
            self.send({"ev": "researching", "text": str(data or "")})
            return
        if kind == "settings":
            self.send({"ev": "settings", "settings": ui_settings(self.c.settings)})
        elif kind == "timer":
            text = data if data and data != "Timer" else "Time's up."
            self.send({"ev": "timer", "text": text})
            if self.voice:
                self.voice.say(text)


def serve(voice: bool = True) -> int:
    """Run as the shell's background process. stdout carries protocol messages only."""
    proto = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1, newline="\n")
    os.dup2(2, 1)                 # stray prints and C libraries write to fd 1: send them to the log
    sys.stdout = sys.stderr
    sys.stdin.reconfigure(encoding="utf-8")
    lock = threading.Lock()

    def send(msg: dict) -> None:
        line = json.dumps(msg, ensure_ascii=False)
        with lock:
            try:
                proto.write(line + "\n")
                proto.flush()
            except (OSError, ValueError):
                os._exit(0)       # the shell has gone

    from .platform.windows.win32 import enable_dpi_awareness
    enable_dpi_awareness()
    bridge = Bridge(Companion(), send, voice=voice)
    bridge.start()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            bridge.handle(json.loads(line))
        except Exception as exc:
            print(f"bad message {line[:200]!r}: {exc!r}", file=sys.stderr, flush=True)
            send({"ev": "error", "text": "The overlay sent something I didn't understand."})
        if bridge._stopped.is_set():
            break
    bridge.shutdown()
    sys.stderr.flush()
    os._exit(0)                   # don't wait on audio/COM threads
