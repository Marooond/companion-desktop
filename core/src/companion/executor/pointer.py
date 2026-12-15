"""Pointing at what the user describes: the element list, resolving a selector to one element,
the highlight ring, and clicking, hovering, scrolling and dragging by element, mark or point.

Safety is here, not in the prompt: a click that would send, buy, check out, book, post, delete or
run a download is refused (it needs a Review card), whether it's aimed by id, by selector, at a mark
or at a point, and nothing is clicked in a page whose Review card is waiting.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from rapidfuzz import fuzz

from ..perception import layout, marks as marksmod, safety
from ..perception.model import Element, Snapshot, area, intersect
from ..perception.select import NoMatch, resolve
from ..platform.base import Rect, WindowInfo
from ..settings import Settings
from .outcome import REFUSED, Outcome, done, failed

BROWSERS = {"chrome.exe", "msedge.exe", "brave.exe", "vivaldi.exe", "opera.exe", "opera_gx.exe", "arc.exe",
            "firefox.exe", "chromium.exe"}
FRESH_S = 180            # a list older than this is read again before acting on it
MOVED_PX = 8
DEFAULT_RING = "#38E1FF"
BIN = re.compile(r"\b(recycle bin|bin|trash|wastebasket|rubbish)\b", re.I)


@dataclass
class Seen:
    """What the user last pointed at, kept so "no, the one before it" still works after the page
    changes and comes back."""
    el: Element
    title: str
    hwnd: int


class Pointer:
    ring_ms = 600                     # how long the ring shows before acting (tests set 0)

    def __init__(self, platform: Any, settings: Settings, on_event: Callable[[str, Any], None],
                 locked_window: Callable[[], int | None] = lambda: None, web: Any = None):
        self.p = platform
        self.web = web                         # the browser helper's pages, when it's connected
        self.settings = settings
        self.on_event = on_event
        self.locked_window = locked_window
        self.seen: Snapshot | None = None      # the list Claude was last shown: its ids mean these
        self.snap: Snapshot | None = None      # the newest reading of the screen
        self.dirty = False                     # something was clicked or scrolled since `snap`
        self.last: Seen | None = None
        self.view: marksmod.View | None = None  # the last picture Claude saw (screen.look / marks)
        self.marks: dict[str, Element] = {}
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ reading the screen
    def _window(self) -> WindowInfo:
        win = self.p.active_window()
        if win is None:
            raise NoMatch("I can't see a window to look at.")
        return win

    @staticmethod
    def is_browser(win: WindowInfo) -> bool:
        return win.process_name in BROWSERS

    def _read(self, win: WindowInfo) -> Snapshot:
        got, source = None, "uia"
        if self.web is not None and self.is_browser(win):
            got = self.web.elements(win)          # the page itself, through the helper: exact and quick
            source = "helper" if got is not None else "uia"
        raw, view = got if got is not None else self.p.screen_elements(win)
        snap = layout.build(raw, view, hwnd=win.hwnd, title=win.title, app=win.app_name or win.process_name,
                            browser=self.is_browser(win), source=source)
        self.snap, self.dirty = snap, False
        return snap

    def _stale(self, snap: Snapshot | None, win: WindowInfo) -> bool:
        return (snap is None or self.dirty or snap.hwnd != win.hwnd or snap.title != win.title
                or snap.age() > FRESH_S)

    def look(self, find: str = "") -> tuple[Outcome, str]:
        with self._lock:
            try:
                win = self._window()
                started = time.monotonic()
                snap = self._read(win)
            except NoMatch as exc:
                return failed(str(exc)), ""
            except Exception as exc:
                return failed("I couldn't read what's on screen.", detail=repr(exc)), ""
            self.seen = snap
            took = time.monotonic() - started
            n = len(snap.elements)
            text = layout.describe(snap, find)
            msg = f"Read the screen ({n} item{'s' if n != 1 else ''}, {len(snap.groups)} group" \
                  f"{'s' if len(snap.groups) != 1 else ''})."
            return done(msg, verified=True, detail=f"{took * 1000:.0f} ms"), text

    # ------------------------------------------------------------------ resolving
    def _rebind(self, el: Element, snap: Snapshot) -> Element | None:
        """The same thing in a newer reading of the screen: by name first, then by place."""
        if snap.get(el.id) is el:
            return el
        pool = [x for e in snap.elements for x in [e] + [p for p in e.parts if p.id]]
        if el.name:
            scored = [(fuzz.ratio(el.name.lower(), e.name.lower()), e) for e in pool if e.name]
            scored = [s for s in scored if s[0] >= 90]
            if scored:
                return max(scored, key=lambda s: (s[0], -abs(s[1].box.top - el.box.top)))[1]
        if el.group and snap.group(el.group):
            same = snap.group(el.group).at(el.row, el.col)
            if same is not None:
                return same
        near = [e for e in pool if e.role == el.role and abs(e.box.left - el.box.left) <= 30
                and abs(e.box.top - el.box.top) <= 30]
        return near[0] if near else None

    def _target(self, target: Any) -> tuple[Element, Snapshot | None, WindowInfo | None]:
        """The element a target means, read fresh if the screen may have changed since."""
        if isinstance(target, str) and target.strip().lower().startswith("m") and target.strip()[1:].isdigit():
            mark = self.marks.get(target.strip().lower())
            if mark is None:
                raise NoMatch(f"There's no mark {target}. Use screen.marks first.")
            return mark, None, None
        win = self._window()
        is_id = isinstance(target, str) or (isinstance(target, dict) and len(target) == 1 and "id" in target)
        if is_id:
            ident = target if isinstance(target, str) else str(target["id"])
            if ident.strip().lower() in ("last", "that", "it"):
                if self.last is None:
                    raise NoMatch("I haven't picked anything yet.")
                old = self.last.el
            else:
                if self.seen is None:
                    raise NoMatch("I haven't read the screen yet. Use screen.elements first.")
                old = self.seen.get(ident)
                if old is None:
                    raise NoMatch(f"There's no {ident} in the list I read. Look again (screen.elements).")
            current = self.seen if self.seen is not None and not self._stale(self.seen, win) else None
            if current is not None and current.get(old.id) is old:
                return old, current, win
            fresh = self._read(win)
            el = self._rebind(old, fresh)
            if el is None:
                raise NoMatch(f"“{old.name[:50] or old.id}” isn't on screen any more.")
            return el, fresh, win
        snap = self.snap if self.snap is not None and not self._stale(self.snap, win) else self._read(win)
        last = self._rebind(self.last.el, snap) if self.last is not None else None
        el = resolve(snap, target, last, crop=self._crop)
        return el, snap, win

    def _crop(self, r: Rect):
        return self.p.grab(r)

    # ------------------------------------------------------------------ acting
    def _ring(self, box: Rect) -> None:
        colour = self.settings.get("orb.resting_colour") or DEFAULT_RING
        self.p.ring(box, self.ring_ms, colour)
        self.on_event("ring", {"rect": [box.left, box.top, box.width, box.height], "ms": self.ring_ms})
        if self.ring_ms:
            time.sleep(self.ring_ms / 1000)

    def _check(self, el: Element, snap: Snapshot | None, win: WindowInfo | None) -> Rect:
        """Where it is now, after making sure it's still there and still visible."""
        if el.ref is None:
            return el.box
        if self.web is not None and type(el.ref).__name__ == "WebRef":
            box, covered = self.web.box(el.ref, scroll=True)     # scrolled into view first if it isn't
            if box is None:
                raise NoMatch(f"“{el.name[:50] or el.id}” isn't on the page any more.")
            if covered:
                raise NoMatch(f"{covered[0].upper() + covered[1:]} is in the way on the page. Close it first "
                              f"(for a cookie banner, say “reject cookies”).")
            if abs(box.top - el.box.top) > MOVED_PX:
                self.dirty = True                 # it scrolled: the rest of the list moved too
            return box
        box = self.p.element_box(el.ref)
        if box is None or box.width < 2 or box.height < 2:
            raise NoMatch(f"“{el.name[:50] or el.id}” isn't on screen any more.")
        view = snap.viewport if snap is not None else box
        seen = intersect(box, view)
        if seen is None or area(seen) * 2 < area(box):
            raise NoMatch(f"“{el.name[:50] or el.id}” has moved off screen. Scroll to it first.")
        return box if abs(box.left - el.box.left) > MOVED_PX or abs(box.top - el.box.top) > MOVED_PX else el.box

    def _guard(self, el: Element, win: WindowInfo | None, browser: bool) -> Outcome | None:
        locked = self.locked_window()
        if locked is not None and win is not None and win.hwnd == locked:
            return Outcome(REFUSED, "The Review card is waiting. Confirm or cancel it there.", False)
        kind = safety.risk(el.name, el.role, el.value, in_browser=browser)
        if kind:
            return Outcome(REFUSED, safety.refusal(el.name, kind), False, detail=f"click refused: {kind}")
        return None

    def _point_guard(self, x: int, y: int) -> tuple[Outcome | None, Element | None]:
        """A click at a point: judged by what's under it."""
        win = self.p.active_window()
        under = self.p.element_at(x, y)
        browser = win is not None and self.is_browser(win)
        if under is None:
            if browser:
                return Outcome(REFUSED, "I can't tell what's at that spot in the page, so I won't click it blind. "
                                        "Use screen.elements, or press it yourself.", False), None
            return None, None
        return self._guard(under, win, browser), under

    def _remember(self, el: Element, win: WindowInfo | None) -> None:
        if el.role != "mark":
            self.last = Seen(el, win.title if win else "", win.hwnd if win else 0)

    def _act(self, target: Any, verb: str, do: Callable[[int, int, Rect], bool]) -> Outcome:
        with self._lock:
            try:
                el, snap, win = self._target(target)
            except NoMatch as exc:
                return failed(str(exc))
            browser = bool(snap.browser) if snap is not None else bool(win and self.is_browser(win))
            aim = el.target()
            if verb in ("click", "double-click", "right-click"):
                if el.role == "mark":
                    cx, cy = aim.box.center
                    blocked, under = self._point_guard(cx, cy)
                else:
                    blocked = self._guard(aim, win, browser) or (self._guard(el, win, browser) if aim is not el
                                                                 else None)
                if blocked is not None:
                    return blocked
            try:
                box = self._check(aim, snap, win)
            except NoMatch as exc:
                return failed(str(exc))
            if win is not None and not self.p.focus(win):
                return failed(f"Couldn't bring {win.app_name or 'the window'} to the front.")
            x, y = box.center
            cover = self.p.covered(x, y, win)
            if cover:
                return failed(cover)
            self._ring(box)
            if not do(x, y, box):
                return failed(f"Couldn't {verb} it.")
            self.dirty = verb not in ("hover", "highlight")
            self._remember(el, win)
            label = el.name[:60] if el.name else el.id
            past = {"click": "Clicked", "double-click": "Double-clicked", "right-click": "Right-clicked",
                    "hover": "Pointing at", "scroll": "Scrolled", "highlight": "Showing"}[verb]
            where = f" (row {el.row}, place {el.col})" if el.group and verb != "highlight" else ""
            return done(f"{past} “{label}”{where}.", verified=False)

    def click(self, target: Any, button: str = "left", double: bool = False) -> Outcome:
        verb = "double-click" if double else ("right-click" if button == "right" else "click")
        return self._act(target, verb, lambda x, y, box: self.p.click_at(x, y, button, double))

    def hover(self, target: Any) -> Outcome:
        return self._act(target, "hover", lambda x, y, box: self.p.pointer_move(x, y))

    def scroll(self, target: Any, direction: str, amount: int) -> Outcome:
        return self._act(target, "scroll", lambda x, y, box: self.p.wheel_at(x, y, direction, amount))

    def highlight(self, target: Any) -> Outcome:
        return self._act(target, "highlight", lambda x, y, box: True)

    # ------------------------------------------------------------------ points (from a picture)
    def remember_view(self, region: Rect, scale: float) -> None:
        self.view = marksmod.View(region, scale)

    def point(self, spec: Any) -> tuple[int, int]:
        """A point given as {x, y} in the last picture Claude saw, mapped to the screen and checked."""
        if not isinstance(spec, dict) or "x" not in spec or "y" not in spec:
            raise NoMatch("A point needs x and y, read off the last screen picture.")
        if self.view is None:
            raise NoMatch("Look at the screen first (screen.look or screen.marks): points are read off that "
                          "picture.")
        try:
            px, py = float(spec["x"]), float(spec["y"])
        except (TypeError, ValueError):
            raise NoMatch("x and y should be numbers.")
        x, y = self.view.to_screen(px, py)
        if not self.view.region.contains(x, y):
            raise NoMatch("That point is outside the picture.")
        if not any(m.rect.contains(x, y) for m in self.p.monitors()):
            raise NoMatch("That point isn't on any screen.")
        return x, y

    def click_at(self, spec: Any, button: str = "left", double: bool = False) -> Outcome:
        with self._lock:
            try:
                x, y = self.point(spec)
            except NoMatch as exc:
                return failed(str(exc))
            blocked, under = self._point_guard(x, y)
            if blocked is not None:
                return blocked
            cover = self.p.covered(x, y, None)
            if cover:
                return failed(cover)
            self._ring(Rect(x - 12, y - 12, x + 12, y + 12))
            if not self.p.click_at(x, y, button, double):
                return failed("Couldn't click there.")
            self.dirty = True
            what = f" on “{under.name[:50]}”" if under is not None and under.name else ""
            return done(f"Clicked{what}.", verified=False)

    def _end(self, spec: Any) -> tuple[int, int, Element | None]:
        if isinstance(spec, dict) and "x" in spec and "y" in spec and len(spec) <= 3:
            x, y = self.point(spec)
            return x, y, None
        el, snap, win = self._target(spec)
        box = self._check(el, snap, win)
        x, y = box.center
        return x, y, el

    def drag(self, src: Any, dst: Any) -> Outcome:
        with self._lock:
            try:
                x1, y1, a = self._end(src)
                x2, y2, b = self._end(dst)
            except NoMatch as exc:
                return failed(str(exc))
            for x, y in ((x1, y1), (x2, y2)):
                cover = self.p.covered(x, y, None)
                if cover:
                    return failed(cover)
            # dropping onto a bin or a delete zone is deleting
            drop = b if b is not None else self.p.element_at(x2, y2)
            if drop is not None and (BIN.search(drop.name or "") or safety.risk(drop.name, "button") == "delete"):
                return Outcome(REFUSED, f"Dropping it on “{drop.name[:40]}” would delete it, so I won't without a "
                                        "Review card. You can drag it yourself.", False)
            self._ring(Rect(min(x1, x2) - 8, min(y1, y2) - 8, max(x1, x2) + 8, max(y1, y2) + 8))
            if not self.p.drag(x1, y1, x2, y2):
                return failed("Couldn't drag it.")
            self.dirty = True
            name = f"“{a.name[:40]}”" if a is not None and a.name else "it"
            return done(f"Dragged {name}.", verified=False)

    # ------------------------------------------------------------------ the vision fallback
    def marks_picture(self, zoom: str | None = None) -> tuple[Outcome, bytes | None, str]:
        with self._lock:
            try:
                win = self._window()
            except NoMatch as exc:
                return failed(str(exc)), None, ""
            cands: list[Rect] = []
            if zoom:
                cell = self.marks.get(str(zoom).strip().lower())
                if cell is None:
                    return failed(f"There's no mark {zoom} to zoom into."), None, ""
                region = cell.box
                boxes = marksmod.grid(region, *marksmod.ZOOM_GRID)
                scale = marksmod.scale_for(region, 900, upscale=True)
            else:
                region = self.p.window_rect(win)
                mon = next((m for m in self.p.monitors() if m.rect.contains(*region.center)), None)
                if mon is not None:
                    region = intersect(region, mon.rect) or mon.rect
                snap = self.snap if self.snap is not None and not self._stale(self.snap, win) else None
                if snap is None:
                    try:
                        snap = self._read(win)
                    except Exception:
                        snap = None
                cands = [e.target().box for e in (snap.elements if snap else []) if intersect(e.box, region)]
                cands = cands[:marksmod.MAX_MARKS]
                boxes = cands or marksmod.grid(region, *marksmod.GRID)
                scale = marksmod.scale_for(region)
            try:
                image = self.p.grab(region)
            except Exception as exc:
                return failed("I couldn't take a picture of the screen.", detail=repr(exc)), None, ""
            self.marks = {f"m{i}": Element("mark", f"mark {i}", b, id=f"m{i}") for i, b in enumerate(boxes, 1)}
            labelled = [(k, m.box) for k, m in self.marks.items()]
            jpeg = marksmod.draw(image, region, labelled, scale)
            self.view = marksmod.View(region, scale)
            if zoom:
                how = "a finer grid inside that cell"
            elif cands:
                how = "numbered boxes around what's on screen"
            else:
                how = "a numbered grid (nothing on screen reported its parts)"
            text = (f"marks m1–m{len(boxes)}: {how}. Answer with ui.click_element {{\"target\": \"m7\"}}; "
                    "to look closer at one cell, screen.marks {\"zoom\": \"m7\"}.")
            return done(f"Marked the screen ({len(boxes)}).", verified=True), jpeg, text

    # ------------------------------------------------------------------ for the next request
    def context(self) -> str:
        """last_elements and last_target for <context>, while they still describe the screen."""
        lines = []
        try:
            win = self.p.active_window()
        except Exception:
            win = None
        if self.seen is not None and win is not None and not self._stale(self.seen, win):
            listing = layout.describe(self.seen, limit=30).splitlines()
            lines.append(f"last_elements ({int(self.seen.age())} s ago, ids still valid):")
            lines += [f"  {line}" for line in listing]
        if self.last is not None:
            e = self.last.el
            where = f", group {e.group} row {e.row} place {e.col}" if e.group else ""
            lines.append(f"last_target: {e.id} {e.role} “{e.name[:60]}”{where} in “{self.last.title[:50]}”")
        return "\n".join(lines)
