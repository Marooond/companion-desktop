"""The link to Companion's browser extension.

The browser starts our native-messaging host when the extension loads; the host opens two
connections to the core (one each way, paired by a random token) and relays frames. Each frame is
JSON: the core sends `{"id", "op", "args"}` and the extension answers `{"id", "ok", "result"|"error"}`;
the extension also sends events such as `{"event": "hello", "browser": "edge"}`.

Several links can be up at once (Chrome and Edge, or two profiles); `link_for` picks the one
showing a given window by its focused state and the active tab's title.
"""

from __future__ import annotations

import itertools
import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

ORIGIN = "chrome-extension://nobdbpbigehahabefiejfdnndfajmpcm/"
EXES = {"msedge.exe": "edge", "chrome.exe": "chrome", "brave.exe": "brave", "vivaldi.exe": "vivaldi",
        "opera.exe": "opera", "opera_gx.exe": "opera", "chromium.exe": "chromium", "arc.exe": "arc"}
NAMES = {"edge": "Edge", "chrome": "Chrome", "brave": "Brave", "vivaldi": "Vivaldi", "opera": "Opera",
         "chromium": "Chromium", "arc": "Arc"}
MAX_FRAME = 64 * 1024 * 1024
WINDOWS_TTL = 0.4                   # a windows list this fresh is reused within one command


class HelperError(RuntimeError):
    pass


class Conn(Protocol):
    def read_frame(self) -> bytes | None: ...
    def write_frame(self, data: bytes) -> None: ...
    def close(self) -> None: ...


def norm_title(t: str) -> str:
    t = re.sub(r"[​‎‏ ]", " ", t or "")
    return " ".join(t.split()).lower()


@dataclass
class _Waiter:
    event: threading.Event = field(default_factory=threading.Event)
    msg: dict | None = None


class Link:
    """One extension (one browser profile)."""

    def __init__(self, pair: str):
        self.pair = pair
        self.up: Conn | None = None          # extension -> core
        self.down: Conn | None = None        # core -> extension
        self.host_pid = 0
        self.browser = ""
        self.version = ""
        self.hello = threading.Event()
        self.closed = False
        self._pending: dict[int, _Waiter] = {}
        self._ids = itertools.count(1)
        self._wlock = threading.Lock()
        self._windows: tuple[float, list] = (0.0, [])

    @property
    def ready(self) -> bool:
        return not self.closed and self.up is not None and self.down is not None and self.hello.is_set()

    @property
    def name(self) -> str:
        return NAMES.get(self.browser, self.browser.title() or "the browser")

    def on_message(self, msg: dict) -> None:
        if isinstance(msg.get("id"), int):
            w = self._pending.get(msg["id"])
            if w is not None:
                w.msg = msg
                w.event.set()
        elif msg.get("event") == "hello":
            self.browser = str(msg.get("browser") or "chromium")[:20]
            self.version = str(msg.get("version") or "")[:20]
            self.hello.set()

    def request(self, op: str, args: dict | None = None, timeout: float = 5.0) -> Any:
        if not self.ready:
            raise HelperError("The browser helper isn't connected.")
        if op not in ("windows", "page"):
            self.forget_windows()                 # tabs are about to change
        rid = next(self._ids)
        w = _Waiter()
        self._pending[rid] = w
        try:
            data = json.dumps({"id": rid, "op": op, "args": args or {}}).encode()
            with self._wlock:
                try:
                    self.down.write_frame(data)
                except OSError as exc:
                    self.close()
                    raise HelperError("The browser helper went away.") from exc
            if not w.event.wait(timeout):
                raise HelperError(f"{self.name} didn't answer in time.")
        finally:
            self._pending.pop(rid, None)
        if w.msg is None:
            raise HelperError("The browser helper went away.")
        if w.msg.get("ok"):
            return w.msg.get("result")
        raise HelperError(str(w.msg.get("error") or "The browser couldn't do that.")[:300])

    def windows(self, fresh: bool = False) -> list[dict]:
        at, cached = self._windows
        if not fresh and time.monotonic() - at < WINDOWS_TTL:
            return cached
        got = self.request("windows", timeout=3.0)
        wins = got if isinstance(got, list) else []
        self._windows = (time.monotonic(), wins)
        return wins

    def forget_windows(self) -> None:
        self._windows = (0.0, [])

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        for conn in (self.up, self.down):
            try:
                if conn is not None:
                    conn.close()
            except Exception:
                pass
        for w in list(self._pending.values()):       # anyone waiting hears at once
            w.event.set()


def active_tab(window: dict) -> dict | None:
    return next((t for t in window.get("tabs") or [] if t.get("active")), None)


class BrowserHelper:
    def __init__(self, on_change: Callable[[], None] = lambda: None):
        self._links: dict[str, Link] = {}
        self._lock = threading.Lock()
        self.on_change = on_change

    # ------------------------------------------------------------------ connections
    def attach(self, conn: Conn) -> None:
        """A new connection from a host (runs on its own thread). The first frame says which half
        of a pair it is; an `up` half then delivers the extension's messages until it closes."""
        try:
            first = json.loads(conn.read_frame() or b"{}")
        except (ValueError, OSError):
            conn.close()
            return
        role, pair = first.get("role"), str(first.get("pair") or "")
        if role not in ("up", "down") or not pair or len(pair) > 64:
            conn.close()
            return
        if role == "up" and first.get("origin") != ORIGIN:
            conn.close()
            return
        with self._lock:
            link = self._links.get(pair)
            if link is None or link.closed:
                link = self._links[pair] = Link(pair)
            if getattr(link, role) is not None:          # a pair is used once
                conn.close()
                return
            setattr(link, role, conn)
            if role == "up":
                link.host_pid = int(first.get("pid") or 0)
        if role == "down":
            return
        try:
            while True:
                frame = conn.read_frame()
                if frame is None:
                    break
                try:
                    msg = json.loads(frame)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    was = link.ready
                    link.on_message(msg)
                    if link.ready and not was:
                        self.on_change()
        except OSError:
            pass
        finally:
            link.close()
            with self._lock:
                if self._links.get(pair) is link:
                    del self._links[pair]
            self.on_change()

    def links(self) -> list[Link]:
        with self._lock:
            return [lk for lk in self._links.values() if lk.ready]

    def status(self) -> dict:
        names = sorted({lk.name for lk in self.links()})
        return {"connected": names}

    def close(self) -> None:
        with self._lock:
            links = list(self._links.values())
            self._links.clear()
        for lk in links:
            lk.close()

    # ------------------------------------------------------------------ which browser window
    def link_for(self, process_name: str, title: str, foreground: bool = True) -> tuple[Link, dict, dict] | None:
        """The link, browser window and active tab showing a window with this title, or None."""
        kind = EXES.get((process_name or "").lower())
        if kind is None:
            return None
        want = norm_title(title)
        best: tuple[int, Link, dict, dict] | None = None
        focused: list[tuple[Link, dict, dict]] = []
        for lk in self.links():
            if lk.browser not in (kind, "chromium"):
                continue
            try:
                wins = lk.windows()
            except HelperError:
                continue
            for w in wins:
                tab = active_tab(w)
                if tab is None:
                    continue
                if w.get("focused"):
                    focused.append((lk, w, tab))
                t = norm_title(tab.get("title") or "")
                if not t or not want.startswith(t):
                    continue
                score = len(t) * 2 + (1 if (w.get("focused") and foreground) else 0)
                if best is None or score > best[0]:
                    best = (score, lk, w, tab)
        if best:
            return best[1], best[2], best[3]
        # the window's title can lag a moment behind its tab's (just after a click or Back): the
        # browser's one focused window is the one in front
        return focused[0] if foreground and len(focused) == 1 else None
