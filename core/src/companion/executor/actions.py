"""One handler per router intent. Each returns an Outcome, verified where possible, with an undo step
where the action can be reversed (SPEC Part C §6 tiers: "just do it" / "do it + offer undo")."""

from __future__ import annotations

import threading
import time
import urllib.parse
from typing import Any, Callable

from ..platform.base import Monitor, Rect, WindowInfo
from ..router.text import format_duration
from ..settings import Settings
from .outcome import FAILED, NEEDS_ATTENTION, REFUSED, Outcome, UndoStep, done, failed

SOURCE = "router"


STOP_AFTER_SCROLL_S = 20      # a bare "stop" this soon after a scroll means stop scrolling
REPEAT_SCROLL_S = 60          # "keep going" this soon after a scroll repeats it


def describe_pick(target: dict, el) -> str:
    """"The cheapest one I can see is “…” at £15.00." for a question the router answered itself."""
    pick = target.get("pick") if isinstance(target, dict) else None
    words = {"cheapest": "The cheapest one I can see", "dearest": "The most expensive one I can see",
             "best_rated": "The best rated one I can see", "most_reviews": "The one with the most reviews"}
    name = (el.name or "").strip()
    if not name:
        name = next((p.name for p in el.parts if p.role == "link" and p.name), "")
    name = name if len(name) <= 70 else name[:67].rstrip() + "…"
    bits = []
    if el.price_text:
        bits.append(f"at {el.price_text}")
    if el.rating is not None and pick in ("best_rated", "most_reviews"):
        bits.append(f"rated {el.rating:g}" + (f" from {el.reviews:,} reviews" if el.reviews else ""))
    return f"{words.get(pick, 'That one')} is “{name}”" + (" " + ", ".join(bits) if bits else "") + "."


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def resolve_monitor(ref: str, monitors: list[Monitor], current: Monitor | None,
                    settings: Settings) -> tuple[Monitor | None, str]:
    if not monitors:
        return None, "I can't see any monitors."
    ordered = sorted(monitors, key=lambda m: (m.rect.left, m.rect.top))
    if ref == "current":
        return current or ordered[0], ""
    if ref == "main":
        dev = settings.get("monitors.main")
        for m in monitors:
            if dev and m.device == dev:
                return m, ""
        return next((m for m in monitors if m.primary), ordered[0]), ""
    if len(monitors) == 1:
        return None, "You only have one monitor connected."
    if ref == "left":
        return ordered[0], ""
    if ref == "right":
        return ordered[-1], ""
    if ref == "other":
        if len(monitors) == 2 and current is not None:
            return next(m for m in monitors if m.device != current.device), ""
        return None, f"You have {len(monitors)} monitors. Which one?"
    if ref.isdigit():
        i = int(ref) - 1
        if 0 <= i < len(ordered):
            return ordered[i], ""
        return None, f"You only have {len(monitors)} monitors."
    if ref.startswith("alias:"):
        dev = (settings.get("monitors.aliases") or {}).get(ref[6:])
        for m in monitors:
            if m.device == dev:
                return m, ""
        return None, f"I don't know which monitor '{ref[6:]}' is any more."
    return None, "I don't know that monitor."


class Timers:
    def __init__(self, notify: Callable[[str, str], None], on_fire: Callable[[str], None] | None = None):
        self._notify = notify
        self._on_fire = on_fire
        self._timers: dict[int, threading.Timer] = {}
        self._next = 1
        self._lock = threading.Lock()

    def start(self, seconds: int, label: str) -> int:
        with self._lock:
            tid = self._next
            self._next += 1

        def fire():
            with self._lock:
                self._timers.pop(tid, None)
            self._notify("Timer" if label == "Timer" else "Reminder", label if label != "Timer" else "Time's up.")
            if self._on_fire:
                self._on_fire(label)

        t = threading.Timer(seconds, fire)
        t.daemon = True
        with self._lock:
            self._timers[tid] = t
        t.start()
        return tid

    def cancel(self, tid: int) -> bool:
        with self._lock:
            t = self._timers.pop(tid, None)
        if t is None:
            return False
        t.cancel()
        return True


class Actions:
    def __init__(self, platform: Any, settings: Settings, on_event: Callable[[str, str], None] | None = None):
        self.p = platform
        self.settings = settings
        self.on_event = on_event or (lambda kind, text: None)
        self.timers = Timers(platform.notify, lambda label: self.on_event("timer", label))
        from .forms import FormService
        self.forms = FormService(platform, settings, lambda kind, data: self.on_event(kind, data))
        from ..browser.helper import BrowserHelper
        from ..browser.pages import Pages
        self.helper = BrowserHelper(on_change=lambda: self.on_event("browser_helper", self.helper.status()))
        self.pages = Pages(self.helper, platform, lambda kind, data: self.on_event(kind, data))
        from .pointer import Pointer
        self.pointer = Pointer(platform, settings, lambda kind, data: self.on_event(kind, data),
                               locked_window=self.forms.locked_window, web=self.pages)
        self.pages.pointer = self.pointer
        from ..card.cards import Cards
        from ..research.cards import domain_of
        self.cards = Cards(settings, lambda kind, data: self.on_event(kind, data),
                           open_url=lambda url: self.do_open_site(url, domain_of(url)),
                           pointer=self.pointer, pages=self.pages, platform=platform)
        self.context_window: WindowInfo | None = None   # "it" inside a sequence
        self._last_scroll: tuple[float, str, str, Any] | None = None   # (when, how, direction, amount)

    # ------------------------------------------------------------------ dispatch
    def run(self, intent: str, slots: dict) -> Outcome:
        handler = getattr(self, "do_" + intent, None)
        if handler is None:
            return failed(f"I don't know how to do '{intent}' yet.")
        return handler(**slots)

    # ------------------------------------------------------------------ helpers
    def _target(self, window: str = "active", app: str | None = None) -> tuple[list[WindowInfo], str]:
        if window == "app" and app:
            wins = self.p.find_app_windows(app)
            return wins, "" if wins else f"{app} isn't open."
        if self.context_window is not None and self.p.window_exists(self.context_window):
            return [self.context_window], ""
        win = self.p.active_window()
        return ([win], "") if win else ([], "I can't tell which window you mean.")

    def _restore_placements(self, saved: list[tuple[WindowInfo, Any]], what: str) -> Outcome:
        ok = all(self.p.set_placement(w, pl) for w, pl in saved if self.p.window_exists(w))
        return done(f"Put {what} back.") if ok else failed(f"Couldn't put {what} back.")

    @staticmethod
    def _label(win: WindowInfo) -> str:
        return win.app_name or (win.title[:40] if win.title else "the window")

    # ------------------------------------------------------------------ apps & sites
    def do_open_app(self, app: str) -> Outcome:
        wins = self.p.find_app_windows(app)
        if wins:
            previous = self.p.active_window()
            if not self.p.focus(wins[0]):
                return failed(f"{app} is open but I couldn't bring it to the front.")
            self.context_window = wins[0]
            undo = UndoStep(f"switch back from {app}",
                            lambda: done("Switched back.") if previous and self.p.focus(previous)
                            else failed("Couldn't switch back."))
            return done(f"Switched to {app}.", undo=undo)
        win = self.p.launch_app(app)
        if win is None:
            return Outcome("done", f"Started {app}, but I couldn't see its window yet.", verified=False)
        self.context_window = win

        def undo_open():
            state = self.p.close_window(win)
            return done(f"Closed {app}.") if state == "closed" else Outcome(
                NEEDS_ATTENTION, f"{app} is asking something before it closes.", False)
        return done(f"Opened {app}.", undo=UndoStep(f"close {app}", undo_open))

    def do_open_site(self, url: str, site: str = "", title_hint: str = "") -> Outcome:
        win = self.p.open_url(url, title_hint)
        name = site.title() if site and "." not in site else (site or url)
        if win is None:
            return Outcome("done", f"Opened {name}, but I couldn't confirm the page loaded.", verified=False)
        self.context_window = win
        undo = UndoStep(f"close the {name} tab",
                        lambda: done("Closed the tab.") if self.p.close_tab(win, title_hint)
                        else failed("That tab isn't in front any more, so I left it."))
        return done(f"Opened {name}.", undo=undo)

    def _play(self, flow: Callable[[str], Any], query: str, where: str) -> Outcome:
        res = flow(query)
        if not res.ok:
            return Outcome(FAILED, res.message, False, res.detail)
        if res.window:
            self.context_window = res.window

        def undo():
            st = self.p.media_command("pause")
            return done("Paused it.") if st.status == "paused" else failed("Couldn't pause it.")
        return Outcome("done", res.message, res.verified, res.detail, UndoStep(f"stop playing on {where}", undo))

    def do_play_youtube(self, query: str) -> Outcome:
        return self._play(self.p.play_youtube, query, "YouTube")

    def do_play_spotify(self, query: str) -> Outcome:
        return self._play(self.p.play_spotify, query, "Spotify")

    def do_play_default(self, query: str) -> Outcome:
        music = (self.settings.get("apps.music") or "spotify").lower()
        if music == "youtube":
            return self.do_play_youtube(query)
        return self.do_play_spotify(query)

    def do_quick_search(self, query: str) -> Outcome:
        template = self.settings.get("apps.search_url") or "https://www.google.com/search?q={query}"
        url = template.replace("{query}", urllib.parse.quote_plus(query))
        win = self.p.open_url(url, "")
        if win is None:
            return Outcome("done", "Searched, but I couldn't confirm the page loaded.", verified=False)
        self.context_window = win
        undo = UndoStep("close the search tab",
                        lambda: done("Closed the tab.") if self.p.close_tab(win, "")
                        else failed("That tab isn't in front any more, so I left it."))
        return done(f"Searching for {query}.", undo=undo)

    # ------------------------------------------------------------------ media
    def do_media(self, action: str, level: int | None = None, delta: int | None = None, bare: bool = False) -> Outcome:
        if bare and self._last_scroll is not None and time.monotonic() - self._last_scroll[0] < STOP_AFTER_SCROLL_S:
            self._last_scroll = None              # "scroll down… keep going… stop": stop scrolling, not the music
            return done("Okay.")
        if action in ("play", "pause", "next", "previous"):
            before = self.p.media_state()
            after = self.p.media_command(action)
            words = {"play": "Playing.", "pause": "Paused.", "next": "Skipped.", "previous": "Went back."}
            if action == "play":
                verified = after.status == "playing"
            elif action == "pause":
                verified = after.status == "paused"
            else:
                verified = after.status != "none"
            if after.status == "none" and before.status == "none":
                return Outcome("done", f"Sent {action}, but no media app answered.", False)
            inverse = {"play": "pause", "pause": "play", "next": "previous", "previous": "next"}[action]
            undo = UndoStep(f"{inverse} the media",
                            lambda: (self.p.media_command(inverse), done("Done."))[1])
            return Outcome("done", words[action], verified, undo=undo)

        vol, muted = self.p.get_volume()
        if action in ("mute", "unmute"):
            want = action == "mute"
            self.p.set_mute(want)
            ok = self.p.get_volume()[1] == want
            undo = UndoStep("restore mute", lambda: (self.p.set_mute(muted), done("Sound restored." if not muted else "Muted again."))[1])
            return Outcome("done", "Muted." if want else "Unmuted.", ok, undo=undo)
        if action == "volume_set":
            new = int(_clamp(level or 0, 0, 100))
        elif action == "volume_step":
            new = int(_clamp(vol + (delta or 0), 0, 100))
        else:
            return failed(f"Unknown media action {action}.")
        self.p.set_volume(new)
        if muted and new > 0:
            self.p.set_mute(False)
        now, _ = self.p.get_volume()

        def undo_volume():
            self.p.set_volume(vol)
            self.p.set_mute(muted)
            return done(f"Volume back to {vol}.")
        return Outcome("done", f"Volume {now}.", abs(now - new) <= 1, undo=UndoStep("restore the volume", undo_volume))

    # ------------------------------------------------------------------ timers
    def do_timer(self, seconds: int, label: str = "Timer") -> Outcome:
        tid = self.timers.start(seconds, label)
        nice = format_duration(seconds)
        msg = f"Timer set for {nice}." if label == "Timer" else f"I'll remind you in {nice}."
        undo = UndoStep("cancel the timer",
                        lambda: done("Timer cancelled.") if self.timers.cancel(tid) else failed("That timer already went off."))
        return done(msg, undo=undo)

    # ------------------------------------------------------------------ screenshots
    def do_screenshot(self, target: str, monitor: str | None = None) -> Outcome:
        if target == "window":
            wins, err = self._target()
            if not wins:
                return failed(err)
            rect = self.p.window_rect(wins[0])
            what = self._label(wins[0])
        elif target == "all":
            mons = self.p.monitors()
            rect = Rect(min(m.rect.left for m in mons), min(m.rect.top for m in mons),
                        max(m.rect.right for m in mons), max(m.rect.bottom for m in mons))
            what = "all screens"
        else:
            current = None
            if monitor in ("current", "other"):
                active = self.p.active_window()
                current = self.p.window_monitor(active) if active else self.p.cursor_monitor()
            mon, err = resolve_monitor(monitor or "current", self.p.monitors(), current, self.settings)
            if mon is None:
                return failed(err)
            rect, what = mon.rect, "that monitor"
        path = self.p.capture(rect)
        copied = self.p.copy_image(path)
        undo = UndoStep("bin the screenshot",
                        lambda: done("Moved it to the Recycle Bin.") if self.p.recycle(path) else failed("Couldn't remove it."))
        msg = "Screenshot saved and copied." if copied else "Screenshot saved."
        return done(msg, verified=path.exists(), undo=undo, detail=f"{what} → {path}")

    # ------------------------------------------------------------------ system
    def do_system(self, action: str, **kw) -> Outcome:
        if action == "lock":
            self.p.lock()
            return done("Locking.", verified=False)
        if action == "radio":
            kind, on = kw["radio"], kw["on"]
            name = "Wi-Fi" if kind == "wifi" else "Bluetooth"
            before = self.p.get_radio(kind)
            if before is None:
                return failed(f"I can't find a {name} radio.")
            if before == on:
                return done(f"{name} is already {'on' if on else 'off'}.")
            ok = self.p.set_radio(kind, on)
            undo = UndoStep(f"turn {name} back {'off' if on else 'on'}",
                            lambda: done(f"{name} back {'off' if on else 'on'}.") if self.p.set_radio(kind, before)
                            else failed(f"Couldn't switch {name} back."))
            if not ok:
                return failed(f"Windows didn't let me switch {name} {'on' if on else 'off'}.")
            return done(f"{name} {'on' if on else 'off'}.", undo=undo)
        if action in ("brightness_set", "brightness_step"):
            before = self.p.get_brightness()
            if not before:
                return failed("I can't control brightness on these screens.")
            if action == "brightness_set":
                target = [int(_clamp(kw["level"], 0, 100))] * len(before)
            else:
                target = [int(_clamp(b + kw["delta"], 0, 100)) for b in before]
            self.p.set_brightness(target)
            after = self.p.get_brightness()
            undo = UndoStep("restore brightness",
                            lambda: (self.p.set_brightness(before), done("Brightness restored."))[1])
            return Outcome("done", f"Brightness {target[0]}.", after[:1] == target[:1], undo=undo)
        return failed(f"Unknown system action {action}.")

    # ------------------------------------------------------------------ windows
    def do_window_move(self, monitor: str, window: str = "active", app: str | None = None) -> Outcome:
        wins, err = self._target(window, app)
        if not wins:
            return failed(err)
        win = wins[0]
        current = self.p.window_monitor(win)
        target, err = resolve_monitor(monitor, self.p.monitors(), current, self.settings)
        if target is None:
            return failed(err)
        placement = self.p.get_placement(win)
        if not self.p.move_to_monitor(win, target):
            return failed(f"Couldn't move {self._label(win)}.")
        self.context_window = win
        moved = self.p.window_monitor(win)
        verified = moved is not None and moved.device == target.device
        label = self._label(win)
        return Outcome("done", f"Moved {label}.", verified,
                       undo=UndoStep(f"move {label} back", lambda: self._restore_placements([(win, placement)], label)))

    def do_window_snap(self, mode: str, window: str = "active", app: str | None = None) -> Outcome:
        if mode == "split":
            wins = self.p.recent_windows(2)
            if len(wins) < 2:
                return failed("I need two open windows to split the screen.")
            mon = self.p.window_monitor(wins[0])
            saved = [(w, self.p.get_placement(w)) for w in wins]
            ok = self.p.snap(wins[0], mon, "left") and self.p.snap(wins[1], mon, "right")
            if not ok:
                return failed("Couldn't split the screen.")
            return done(f"Split {self._label(wins[0])} and {self._label(wins[1])}.",
                        undo=UndoStep("unsplit", lambda: self._restore_placements(saved, "both windows")))
        wins, err = self._target(window, app)
        if not wins:
            return failed(err)
        win = wins[0]
        mon = self.p.window_monitor(win)
        placement = self.p.get_placement(win)
        if not self.p.snap(win, mon, mode):
            return failed(f"Couldn't snap {self._label(win)}.")
        self.context_window = win
        label = self._label(win)
        return done(f"Snapped {label} {mode.replace('-', ' ')}.",
                    undo=UndoStep(f"put {label} back", lambda: self._restore_placements([(win, placement)], label)))

    def do_window_state(self, state: str, window: str = "active", app: str | None = None) -> Outcome:
        if state == "show_desktop":
            self.p.show_desktop()
            return done("Showing the desktop.", verified=False,
                        undo=UndoStep("bring the windows back", lambda: (self.p.show_desktop(), done("Windows back."))[1]))
        wins, err = self._target(window, app)
        if not wins:
            return failed(err)
        win = wins[0]
        if state == "minimise_others":
            return self._minimise_others(win)
        placement = self.p.get_placement(win)
        if not self.p.set_window_state(win, state):
            return failed(f"Couldn't {state} {self._label(win)}.")
        self.context_window = win
        label = self._label(win)
        words = {"minimise": "Minimised", "maximise": "Maximised", "restore": "Restored"}
        return done(f"{words.get(state, state)} {label}.",
                    undo=UndoStep(f"put {label} back", lambda: self._restore_placements([(win, placement)], label)))

    def _minimise_others(self, keep: WindowInfo) -> Outcome:
        """'…and minimise everything else': every other window down, this one in front."""
        others = [w for w in self.p.recent_windows(60) if w.hwnd != keep.hwnd]
        saved = [(w, self.p.get_placement(w)) for w in others]
        down = [w for w in others if self.p.set_window_state(w, "minimise")]
        self.p.focus(keep)
        self.context_window = keep
        label = self._label(keep)
        return done(f"Minimised everything except {label}.", verified=len(down) == len(others),
                    undo=UndoStep("bring the other windows back",
                                  lambda: self._restore_placements(saved, "the other windows")))

    def do_close(self, window: str = "active", app: str | None = None) -> Outcome:
        wins, err = self._target(window, app)
        if not wins:
            return failed(err)
        label = app or self._label(wins[0])
        exes = {w.exe for w in wins if w.exe}
        results = [self.p.close_window(w) for w in wins]
        self.context_window = None
        if "prompting" in results:
            return Outcome(NEEDS_ATTENTION, f"{label} is asking about unsaved changes. Over to you.", False)
        if any(r != "closed" for r in results):
            # some apps ask inside their own window (no separate dialog), so assume it's waiting on you
            return Outcome(NEEDS_ATTENTION, f"{label} is still open. It may be asking you something.", False)

        def reopen():
            if app and self.p.launch_app(app):
                return done(f"Reopened {app}.", detail="Unsaved work or tabs may not come back.")
            if exes and all(self.p.relaunch(e) for e in exes):
                return done(f"Reopened {label}.", verified=False)
            return failed(f"Couldn't reopen {label}.")
        return done(f"Closed {label}.", undo=UndoStep(f"reopen {label}", reopen))

    # ------------------------------------------------------------------ layouts
    def do_layout(self, action: str, name: str) -> Outcome:
        key = f"layouts.{name}"
        if action == "save":
            entries = self.p.snapshot_layout()
            if not entries:
                return failed("There are no windows to save.")
            previous = self.settings.update({key: entries}, source=SOURCE)[key]
            self.on_event("settings", "layouts")
            undo = UndoStep(f"forget the {name} layout",
                            lambda: (self.settings.update({key: previous}, source=SOURCE),
                                     self.on_event("settings", "layouts"), done("Layout change undone."))[2])
            return done(f"Saved the {name} layout ({len(entries)} windows).", undo=undo)
        entries = self.settings.get(key)
        if not entries:
            return failed(f"There's no layout called {name}.")
        res = self.p.restore_layout(entries)
        moved, launched, missing = res["moved"], res["launched"], res["missing"]

        def undo():
            for w in launched:
                self.p.close_window(w)
            return self._restore_placements(moved, "the windows")
        msg = f"{name.title()} layout ready."
        if missing:
            msg += f" Couldn't find {', '.join(missing)}."
        return Outcome("done", msg, not missing, undo=UndoStep(f"undo the {name} layout", undo))

    # ------------------------------------------------------------------ keyboard & mouse
    def do_input(self, action: str, **kw) -> Outcome:
        locked = self.forms.locked_window()
        if locked is not None:
            # a Review card is waiting: Enter or a click in that page could send the form without it
            front = self.p.active_window()
            if front is not None and front.hwnd == locked and (
                    action == "click" or (action == "keys" and "enter" in kw.get("keys", []))):
                return Outcome(REFUSED, "The Review card is waiting. Confirm or cancel it there.", False)
        if action == "click":
            ok = self.p.click(kw.get("button", "left"), kw.get("double", False))
            return done("Clicked.", verified=False) if ok else failed("Couldn't click.")
        wins, err = self._target()
        if not wins:
            return failed(err)
        win = wins[0]
        if action == "keys":
            ok = self.p.send_keys(kw["keys"], win)
            desc = kw.get("label") or "+".join(kw["keys"])
            return done(f"Pressed {desc}.", verified=False) if ok else failed(
                f"Couldn't get {self._label(win)} in front to press {desc}.")
        if action == "type":
            ok = self.p.type_text(kw["text"], win)
            return done("Typed it.", verified=False) if ok else failed(
                f"Couldn't get {self._label(win)} in front to type.")
        if action == "scroll":
            ok = self.p.scroll(kw["direction"], kw.get("amount", 5), win)
            if ok:
                self._last_scroll = (time.monotonic(), "input", kw["direction"], kw.get("amount", 5))
                self.pointer.dirty = True
            return done("Scrolled.", verified=False) if ok else failed("Couldn't scroll.")
        return failed(f"Unknown input action {action}.")

    # ------------------------------------------------------------------ pointing by description
    def do_point(self, target: dict, action: str = "click", button: str = "left", double: bool = False,
                 answer: bool = False) -> Outcome:
        """"click the third one", "the cheapest one", "no, the one before it": read the screen, count
        in code, ring it, then act. Risky clicks are refused inside the pointer."""
        if action == "hover":
            return self.pointer.hover(target)
        if action == "highlight":
            out = self.pointer.highlight(target)
            if answer and out.ok and self.pointer.last is not None:
                out.message = describe_pick(target, self.pointer.last.el)
            return out
        return self.pointer.click(target, button, double)

    # ------------------------------------------------------------------ the page in front
    def do_browser(self, action: str, tab: str | None = None, text: str = "", direction: str = "down",
                   amount: str = "page", url: str = "", site: str = "", title_hint: str = "") -> Outcome:
        if action == "cookies":
            return self.pages.cookies()
        if action == "find":
            return self.pages.find(text)
        if action == "switch":
            out = self.pages.switch(tab)
            if not out.ok and url:                  # no such tab: open the site instead
                return self.do_open_site(url, site, title_hint)
            return out
        if action == "close":
            return self.pages.close(tab)
        if action == "scroll":
            out = self.pages.scroll(direction, amount)
            if out.ok and amount not in ("top", "bottom"):
                self._last_scroll = (time.monotonic(), "page", direction, amount)
            return out
        return failed(f"I don't know how to do that in a browser ({action}).")

    def do_repeat_scroll(self) -> Outcome:
        """"keep going" / "a bit more": the last scroll again, if there was one just now."""
        last = self._last_scroll
        if last is None or time.monotonic() - last[0] > REPEAT_SCROLL_S:
            return failed("Keep going with what? Say “scroll down” first.")
        _, how, direction, amount = last
        if how == "page":
            return self.do_browser("scroll", direction=direction, amount=amount)
        return self.do_input("scroll", direction=direction, amount=amount)

    # ------------------------------------------------------------------ web forms
    def do_fill_form(self) -> Outcome:
        """Fill in the form in the browser with your saved details, then show the Review card."""
        return self.forms.fill_saved()

    # ------------------------------------------------------------------ settings by voice
    def do_persona_simple(self, key: str, value: Any = None, delta: float | None = None,
                          colour_name: str | None = None, say: str | None = None) -> Outcome:
        old = self.settings.get(key)
        if delta is not None:
            value = round(_clamp((old or 1.0) + delta, 0.5, 2.0), 2)
            msg = "Okay, talking faster." if delta > 0 else "Okay, talking slower."
            if value == old:
                return done("That's as far as it goes.")
        else:
            msg = say or (f"Okay, I'm {colour_name} now." if colour_name else "Done.")
        self.settings.update({key: value}, source=SOURCE)
        self.on_event("settings", key)
        undo = UndoStep("change it back",
                        lambda: (self.settings.update({key: old}, source=SOURCE), self.on_event("settings", key),
                                 done("Changed it back."))[2])
        return done(msg, verified=self.settings.get(key) == value, undo=undo)

    # ------------------------------------------------------------------ small talk
    def do_dismiss(self, reply: str = "Okay.") -> Outcome:
        return done(reply)

    # ------------------------------------------------------------------ sequences
    def do_sequence(self, steps: list[dict]) -> Outcome:
        self.context_window = None
        outcomes: list[Outcome] = []
        try:
            for step in steps:
                out = self.run(step["intent"], step["slots"])
                outcomes.append(out)
                if out.status != "done":
                    break
                time.sleep(0.15)  # let the UI settle between steps
        finally:
            self.context_window = None
        undos = [o.undo for o in outcomes if o.undo]

        def undo_all():
            results = [u.run() for u in reversed(undos)]
            bad = [r for r in results if not r.ok]
            return done("Undid all of that.") if not bad else failed(bad[0].message)
        last = outcomes[-1]
        message = " ".join(o.message for o in outcomes)
        verified = all(o.verified for o in outcomes)
        undo = UndoStep("undo those steps", undo_all) if undos else None
        if last.status != "done":
            return Outcome(last.status, message, False, last.detail, undo)
        return Outcome("done", message, verified, undo=undo)
