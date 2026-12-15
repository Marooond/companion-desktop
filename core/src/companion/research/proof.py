"""Proof screenshots for research answers (SPEC Part C §7, `web.capture_proof`).

Opens each source in a hidden Edge (or Chrome) with a brand-new profile, so no cookies, logins or
history of yours are involved, finds the quoted passage on the page, highlights it, and takes a
cropped screenshot around it. If the passage isn't on the page, it says so and shows the top of the
page instead: the card then flags that source rather than pretending it proved anything.

The browser is driven over the DevTools protocol (a local websocket) and closed straight after.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

WIDTH, HEIGHT = 1280, 900          # the page's viewport, CSS px
PAD = 150                          # context above and below the passage
MAX_SHOT_H = 760
LOAD_TIMEOUT = 15.0
SOURCE_TIMEOUT = 30.0
START_TIMEOUT = 12.0

BROWSERS = (
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
)


class ProofError(Exception):
    pass


@dataclass
class Proof:
    image: bytes | None = None      # JPEG
    found: bool = False             # the passage was on the page (and is highlighted)
    partial: bool = False           # only part of it matched
    error: str = ""                 # why there's no screenshot at all


def find_browser(prefer: str = "chrome") -> str | None:
    """Edge or Chrome for the hidden proof browser: the one chosen in Settings › Apps first."""
    order = sorted(BROWSERS, key=lambda raw: 0 if (prefer != "edge") == ("chrome.exe" in raw.lower()) else 1)
    for raw in order:
        path = Path(os.path.expandvars(raw))
        if path.is_file():
            return str(path)
    return None


def is_web_url(url: str) -> bool:
    try:
        u = urlparse(url)
    except ValueError:
        return False
    return u.scheme in ("http", "https") and bool(u.hostname) and u.hostname not in ("localhost",) \
        and not u.hostname.startswith("127.") and not u.hostname.endswith(".local")


# ---------------------------------------------------------------- the DevTools connection
class CDP:
    """A minimal DevTools-protocol client: numbered calls, events per session."""

    def __init__(self, ws_url: str):
        from websockets.sync.client import connect
        self.ws = connect(ws_url, max_size=64 * 1024 * 1024, open_timeout=10)
        self._next = 0
        self._lock = threading.Lock()
        self._cv = threading.Condition()
        self._replies: dict[int, dict] = {}
        self._events: list[tuple[str | None, str, dict]] = []
        self._closed = False
        threading.Thread(target=self._read, name="cdp", daemon=True).start()

    def _read(self) -> None:
        try:
            for raw in self.ws:
                msg = json.loads(raw)
                with self._cv:
                    if "id" in msg:
                        self._replies[msg["id"]] = msg
                    elif "method" in msg:
                        self._events.append((msg.get("sessionId"), msg["method"], msg.get("params") or {}))
                        del self._events[:-200]
                    self._cv.notify_all()
        except Exception:
            pass
        with self._cv:
            self._closed = True
            self._cv.notify_all()

    def call(self, method: str, params: dict | None = None, session: str | None = None,
             timeout: float = 20.0) -> dict:
        with self._lock:
            self._next += 1
            mid = self._next
        msg: dict = {"id": mid, "method": method, "params": params or {}}
        if session:
            msg["sessionId"] = session
        self.ws.send(json.dumps(msg))
        deadline = time.monotonic() + timeout
        with self._cv:
            while mid not in self._replies:
                left = deadline - time.monotonic()
                if self._closed or left <= 0:
                    raise ProofError(f"the browser didn't answer {method}")
                self._cv.wait(min(left, 0.5))
            reply = self._replies.pop(mid)
        if "error" in reply:
            raise ProofError(f"{method}: {reply['error'].get('message', 'failed')}")
        return reply.get("result") or {}

    def wait_event(self, method: str, session: str, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        with self._cv:
            while True:
                for i, (sid, m, _) in enumerate(self._events):
                    if sid == session and m == method:
                        del self._events[i]
                        return True
                left = deadline - time.monotonic()
                if self._closed or left <= 0:
                    return False
                self._cv.wait(min(left, 0.5))

    def close(self) -> None:
        try:
            self.ws.close()
        except Exception:
            pass


# ---------------------------------------------------------------- finding the passage on the page
# Runs in the page. Hides cookie banners and other overlays, finds the passage (allowing for
# different quotes, dashes and spacing, and falling back to the longest run of its words that's
# there), highlights it and returns where it is in document coordinates.
FIND_JS = r"""
(function (passage) {
  document.documentElement.style.setProperty('overflow', 'auto', 'important');
  if (document.body) document.body.style.setProperty('overflow', 'auto', 'important');
  var all = document.body ? document.body.getElementsByTagName('*') : [];
  for (var i = 0; i < all.length && i < 20000; i++) {
    var e = all[i], cs = getComputedStyle(e);
    if (cs.position === 'fixed' || cs.position === 'sticky') {
      var r = e.getBoundingClientRect();
      if (r.height > 40 && r.width > 200) e.style.setProperty('display', 'none', 'important');
    }
  }

  function ascii(s) {
    return s.replace(/[\u2018\u2019\u201B\u2032]/g, "'").replace(/[\u201C\u201D\u201F\u2033]/g, '"')
            .replace(/[\u2010-\u2015\u2212]/g, '-').replace(/\u2026/g, '...').replace(/\s+/g, ' ').trim();
  }
  function curly(s) { return s.replace(/'/g, '\u2019'); }
  function find(phrase) {            // the browser's own find: matches the text as rendered
    if (!phrase || phrase.length < 3) return null;
    var sel = getSelection(); sel.removeAllRanges(); scrollTo(0, 0);
    if (window.find(phrase, false, false, true, false, false, false) && sel.rangeCount) {
      var r = sel.getRangeAt(0).cloneRange(); sel.removeAllRanges(); return r;
    }
    return null;
  }

  var want = ascii(passage || ''), range = null, partial = false;
  var tries = [passage, want, curly(want)];
  for (var t = 0; t < tries.length && !range; t++) range = find((tries[t] || '').trim());
  if (!range && want) {
    // not word for word: the longest run of its words that is on the page. Quotes in a citation
    // often join bits of a sentence with "..."; each bit is tried too.
    var bits = want.split(/\s*\.\.\.\s*/).filter(function (x) { return x.split(' ').length >= 4; });
    bits.sort(function (x, y) { return y.length - x.length; });
    outer: for (var bi = 0; bi < bits.length; bi++) {
      var words = bits[bi].split(' '), n = words.length;
      var sizes = [n, Math.ceil(n * 0.66), Math.ceil(n / 2), 12, 8, 6, 5].filter(function (x, i, a) {
        return x >= 5 && x <= n && a.indexOf(x) === i; });
      for (var si = 0; si < sizes.length; si++) {
        for (var st = 0; st + sizes[si] <= n; st++) {
          var phrase = words.slice(st, st + sizes[si]).join(' ');
          range = find(phrase) || find(curly(phrase));
          if (range) { partial = sizes[si] < want.split(' ').length; break outer; }
        }
      }
    }
  }
  var title = document.title || '';
  var docW = Math.max(document.documentElement.scrollWidth, innerWidth);
  scrollTo(0, 0);
  if (!range) return { found: false, title: title, docW: docW };

  var el = range.startContainer.nodeType === 1 ? range.startContainer : range.startContainer.parentElement;
  if (el && el.scrollIntoView) el.scrollIntoView({ block: 'center' });
  var style = document.createElement('style');
  style.textContent = '::highlight(companion-proof){background:#ffe066;color:#111}';
  (document.head || document.documentElement).appendChild(style);
  if (window.CSS && CSS.highlights && window.Highlight) CSS.highlights.set('companion-proof', new Highlight(range));
  var r2 = range.getBoundingClientRect();
  var box = document.createElement('div');
  box.style.cssText = 'position:absolute;pointer-events:none;z-index:2147483647;border:3px solid #FFB547;' +
    'border-radius:6px;box-shadow:0 0 0 4px rgba(255,181,71,.25)';
  box.style.left = (r2.left + scrollX - 6) + 'px'; box.style.top = (r2.top + scrollY - 5) + 'px';
  box.style.width = (r2.width + 12) + 'px'; box.style.height = (r2.height + 10) + 'px';
  document.body.appendChild(box);
  return { found: true, partial: partial, title: title, docW: docW,
           x: r2.left + scrollX, y: r2.top + scrollY, w: r2.width, h: r2.height };
})(%s)
"""


def shot_clip(found: dict) -> dict:
    """The part of the page to keep: the passage with some context, at the page's full width."""
    width = min(max(320, int(found.get("docW") or WIDTH)), WIDTH)
    if not found.get("found"):
        return {"x": 0, "y": 0, "width": width, "height": 640, "scale": 1}
    top = max(0.0, float(found["y"]) - PAD)
    height = min(MAX_SHOT_H, float(found["h"]) + 2 * PAD)
    return {"x": 0, "y": round(top), "width": width, "height": round(height), "scale": 1}


# ---------------------------------------------------------------- the browser
class ProofBrowser:
    """One hidden browser for a card's proofs; closed (and its profile deleted) afterwards."""

    def __init__(self, exe: str | None = None):
        self.exe = exe or find_browser()
        if not self.exe:
            raise ProofError("I need Microsoft Edge or Google Chrome for proof screenshots")
        self.profile = tempfile.mkdtemp(prefix="companion-proof-")
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self.proc = subprocess.Popen(
            [self.exe, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={self.profile}",
             "--no-first-run", "--no-default-browser-check", "--disable-extensions", "--disable-sync",
             "--mute-audio", "--hide-scrollbars", "--disable-notifications", f"--window-size={WIDTH},{HEIGHT}",
             "about:blank"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
        try:
            self.cdp = CDP(self._ws_url())
            self.cdp.call("Browser.setDownloadBehavior", {"behavior": "deny"})
        except Exception:
            self.close()
            raise

    def _ws_url(self) -> str:
        port_file = Path(self.profile) / "DevToolsActivePort"
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise ProofError("the browser closed straight away")
            try:
                lines = port_file.read_text(encoding="utf-8").split()
                if len(lines) >= 2:
                    return f"ws://127.0.0.1:{int(lines[0])}{lines[1]}"
            except (OSError, ValueError):
                pass
            time.sleep(0.1)
        raise ProofError("the browser didn't start in time")

    def capture(self, url: str, passage: str) -> Proof:
        if not is_web_url(url):
            return Proof(error="not a web page address")
        cdp = self.cdp
        target = cdp.call("Target.createTarget", {"url": "about:blank"})["targetId"]
        try:
            s = cdp.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
            cdp.call("Page.enable", session=s)
            cdp.call("Emulation.setDeviceMetricsOverride",
                     {"width": WIDTH, "height": HEIGHT, "deviceScaleFactor": 1, "mobile": False}, session=s)
            nav = cdp.call("Page.navigate", {"url": url}, session=s, timeout=LOAD_TIMEOUT)
            if nav.get("errorText"):
                return Proof(error=f"the page didn't load ({nav['errorText']})")
            cdp.wait_event("Page.loadEventFired", s, LOAD_TIMEOUT)    # slow pages: carry on anyway
            time.sleep(1.0)                                            # late scripts and layout
            res = cdp.call("Runtime.evaluate", {"expression": FIND_JS % json.dumps(passage or ""),
                                                "returnByValue": True}, session=s)
            found = (res.get("result") or {}).get("value") or {}
            time.sleep(0.3)                                            # lazy images near the passage
            shot = cdp.call("Page.captureScreenshot", {"format": "jpeg", "quality": 82, "clip": shot_clip(found),
                                                       "captureBeyondViewport": True}, session=s)
            image = base64.b64decode(shot.get("data") or "")
            return Proof(image=image or None, found=bool(found.get("found")), partial=bool(found.get("partial")),
                         error="" if image else "the screenshot came back empty")
        finally:
            try:
                cdp.call("Target.closeTarget", {"targetId": target}, timeout=5)
            except ProofError:
                pass

    def close(self) -> None:
        cdp = getattr(self, "cdp", None)
        if cdp is not None:
            try:
                cdp.call("Browser.close", timeout=3)
            except Exception:
                pass
            cdp.close()
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        shutil.rmtree(self.profile, ignore_errors=True)


def capture_all(sources: list[tuple[str, str]], on_done, browser_factory=ProofBrowser, prefer: str = "chrome") -> None:
    """Capture each (url, passage) in parallel tabs of one hidden browser, calling
    on_done(index, Proof) as each finishes. Never raises: failures arrive as Proof(error=...)."""
    try:
        browser = ProofBrowser(find_browser(prefer)) if browser_factory is ProofBrowser else browser_factory()
    except Exception as exc:  # noqa: BLE001 - reported on the card
        for i in range(len(sources)):
            on_done(i, Proof(error=str(exc)))
        return

    reported: set[int] = set()
    lock = threading.Lock()

    def report(i: int, proof: Proof) -> None:
        with lock:
            if i in reported:
                return
            reported.add(i)
        on_done(i, proof)

    def one(i: int, url: str, passage: str) -> None:
        try:
            proof = browser.capture(url, passage)
        except Exception as exc:  # noqa: BLE001
            proof = Proof(error=str(exc) or "the page couldn't be captured")
        report(i, proof)

    threads = [threading.Thread(target=one, args=(i, u, p), name=f"proof-{i}", daemon=True)
               for i, (u, p) in enumerate(sources)]
    for t in threads:
        t.start()
    deadline = time.monotonic() + SOURCE_TIMEOUT
    for t in threads:
        t.join(max(0.0, deadline - time.monotonic()))
    for i in range(len(sources)):
        report(i, Proof(error="the page took too long to load"))     # no-op for the ones that finished
    browser.close()
