"""Windows implementation of the platform interface the executor uses (tests use tests/fakes.py)."""

from __future__ import annotations

import functools
import os
import subprocess
import time
from pathlib import Path
from typing import Any

import win32api

from ... import timing
from ...router.catalog import AppEntry
from ...settings import Settings
from ..base import FlowResult, MediaState, Monitor, Rect, WindowInfo
from . import media, system, win32
from .apps import AppIndex
from .browser import Browser, type_guarded


def init_thread() -> None:
    """Call once in any thread that will use this platform (COM for UIA, shell and audio)."""
    import pythoncom
    pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)


# calls that change something on the PC: the first one in a command is when it was "sent"
ACTING = ("relaunch", "set_placement", "move_to_monitor", "snap", "set_window_state", "show_desktop", "focus",
          "close_window", "close_tab", "play_youtube", "play_spotify", "media_command", "set_volume", "set_mute",
          "lock", "set_radio", "set_brightness", "capture", "send_keys", "type_text", "scroll", "click", "click_at",
          "pointer_move", "wheel_at", "drag", "restore_layout")


def _timed(fn):
    @functools.wraps(fn)
    def call(*args, **kw):
        timing.sent()
        return fn(*args, **kw)
    return call


class WindowsPlatform:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.apps = AppIndex()
        self.browser = Browser(self.apps, lambda: settings.get("apps.browser") or "chrome")

    def refresh_apps(self) -> list[AppEntry]:
        return self.apps.refresh()

    def _annotate(self, w: WindowInfo | None) -> WindowInfo | None:
        if w is not None and not w.app_name:
            app = self.apps.app_for_window(w)
            if app:
                w.app_name = app.name
        return w

    # ---------------------------------------------------------------- apps
    def find_app_windows(self, name: str) -> list[WindowInfo]:
        return self.apps.windows_for(name)

    def launch_app(self, name: str) -> WindowInfo | None:
        return self.apps.launch(name)

    def relaunch(self, exe: str) -> bool:
        if not exe or "\\windowsapps\\" in exe.lower() or not os.path.isfile(exe):
            return False
        subprocess.Popen([exe])
        return True

    # ---------------------------------------------------------------- windows
    def active_window(self) -> WindowInfo | None:
        return self._annotate(win32.active_window())

    def recent_windows(self, n: int) -> list[WindowInfo]:
        return [self._annotate(w) for w in win32.recent_windows(n)]

    def window_exists(self, w: WindowInfo) -> bool:
        return win32.window_exists(w.hwnd)

    def monitors(self) -> list[Monitor]:
        return win32.monitors()

    def cursor_monitor(self) -> Monitor:
        return win32.cursor_monitor()

    def window_monitor(self, w: WindowInfo) -> Monitor:
        return win32.monitor_of_window(w.hwnd)

    def window_rect(self, w: WindowInfo) -> Rect:
        return win32.frame_rect(w.hwnd)

    def get_placement(self, w: WindowInfo) -> Any:
        return win32.get_placement(w.hwnd)

    def set_placement(self, w: WindowInfo, placement: Any) -> bool:
        return win32.set_placement(w.hwnd, placement)

    def move_to_monitor(self, w: WindowInfo, mon: Monitor) -> bool:
        return win32.move_to_monitor(w.hwnd, mon, maximise=True)

    def snap(self, w: WindowInfo, mon: Monitor, position: str) -> bool:
        return win32.snap(w.hwnd, mon, position)

    def set_window_state(self, w: WindowInfo, state: str) -> bool:
        return win32.set_state(w.hwnd, state)

    def show_desktop(self) -> None:
        win32.press(["win", "d"])

    def focus(self, w: WindowInfo) -> bool:
        return win32.focus(w.hwnd)

    def close_window(self, w: WindowInfo) -> str:
        return win32.close(w.hwnd)

    # ---------------------------------------------------------------- browser & music
    def open_url(self, url: str, title_hint: str = "") -> WindowInfo | None:
        return self.browser.open_url(url, title_hint)

    def close_tab(self, w: WindowInfo, title_hint: str = "") -> bool:
        return self.browser.close_tab(w, title_hint)

    def play_youtube(self, query: str) -> FlowResult:
        return self.browser.play_youtube(query)

    def play_spotify(self, query: str) -> FlowResult:
        return self.browser.play_spotify(query)

    # ---------------------------------------------------------------- media
    def media_state(self) -> MediaState:
        return media.current()

    def media_command(self, action: str) -> MediaState:
        return media.command(action)

    def get_volume(self) -> tuple[int, bool]:
        return media.get_volume()

    def set_volume(self, percent: int) -> None:
        media.set_volume(percent)

    def set_mute(self, muted: bool) -> None:
        media.set_mute(muted)

    # ---------------------------------------------------------------- system
    def lock(self) -> None:
        win32.lock_workstation()

    def get_radio(self, kind: str) -> bool | None:
        return system.get_radio(kind)

    def set_radio(self, kind: str, on: bool) -> bool:
        return system.set_radio(kind, on)

    def get_brightness(self) -> list[int]:
        return system.get_brightness()

    def set_brightness(self, levels: list[int]) -> None:
        system.set_brightness(levels)

    def capture(self, rect: Rect) -> Path:
        return system.capture(rect, system.screenshots_dir(self.settings.get("screenshots.folder")))

    def capture_jpeg(self, rect: Rect) -> bytes:
        return system.capture_jpeg(rect)

    def copy_text(self, text: str) -> bool:
        return system.copy_text(text)

    def clipboard_text(self) -> str:
        return system.clipboard_text()

    # -- web forms (UI Automation on the user's own browser)
    def form_read(self, w: WindowInfo, with_options: bool = True):
        from . import forms
        return forms.read(w.hwnd, with_options)

    def form_fill(self, w: WindowInfo, ref: str, text: str) -> bool:
        from . import forms
        return forms.fill(w.hwnd, ref, text)

    def form_choose(self, w: WindowInfo, ref: str, option: str) -> bool:
        from . import forms
        return forms.choose(w.hwnd, ref, option)

    def form_tick(self, w: WindowInfo, ref: str, on: bool) -> bool:
        from . import forms
        return forms.tick(w.hwnd, ref, on)

    def form_press(self, w: WindowInfo, ref: str) -> bool:
        from . import forms
        return forms.press(w.hwnd, ref)

    def window_jpeg(self, w: WindowInfo) -> bytes:
        """A picture of one window, kept in memory (the Review card's 'screenshot of the filled form')."""
        return system.capture_jpeg(win32.frame_rect(w.hwnd))

    def copy_image(self, path: Path) -> bool:
        return system.copy_image(path)

    def recycle(self, path: Path) -> bool:
        return system.recycle(path)

    def notify(self, title: str, body: str) -> None:
        system.notify(title, body)

    # ---------------------------------------------------------------- keyboard & mouse
    def send_keys(self, keys: list[str], w: WindowInfo) -> bool:
        if not win32.focus(w.hwnd):
            return False
        time.sleep(0.05)
        return win32.press(keys)

    def type_text(self, text: str, w: WindowInfo) -> bool:
        if not win32.focus(w.hwnd):
            return False
        time.sleep(0.05)
        return type_guarded(w.hwnd, text)

    def scroll(self, direction: str, amount: int, w: WindowInfo) -> bool:
        if not win32.focus(w.hwnd):
            return False
        # the wheel scrolls whatever is under the pointer; borrow the pointer if it isn't over the target
        moved = None
        if win32.window_under_cursor_pid() != w.pid:
            moved = win32api.GetCursorPos()
            win32api.SetCursorPos(win32.frame_rect(w.hwnd).center)
            time.sleep(0.03)
        ok = win32.wheel(direction, amount)
        if moved:
            time.sleep(0.05)
            win32api.SetCursorPos(moved)
        return ok

    def click(self, button: str = "left", double: bool = False) -> bool:
        return win32.mouse_click(button, double)

    # -- pointing (perception): what's on screen, and the mouse at a point
    def screen_elements(self, w: WindowInfo):
        from . import elements
        from ...executor.pointer import BROWSERS
        return elements.collect(w.hwnd, browser=w.process_name in BROWSERS)

    def element_box(self, ref) -> Rect | None:
        from . import elements
        return elements.box_of(ref)

    def page_rect(self, w: WindowInfo) -> Rect | None:
        """Where a browser window's page sits on screen (below its tabs and address bar)."""
        from . import elements
        return elements._page_rect(w.hwnd)

    def client_rect(self, w: WindowInfo) -> Rect | None:
        return win32.client_rect(w.hwnd)

    def serve_browser_helper(self, on_connection):
        """Start the pipe the browser helper's host connects to; returns something with stop()."""
        from .pipe import PipeServer
        server = PipeServer(on_connection)
        server.start()
        return server

    def element_at(self, x: int, y: int):
        from . import elements
        return elements.at_point(x, y)

    def pointer_move(self, x: int, y: int) -> bool:
        return win32.cursor_to(x, y)

    def click_at(self, x: int, y: int, button: str = "left", double: bool = False) -> bool:
        if not win32.cursor_to(x, y):
            return False
        time.sleep(0.03)
        return win32.mouse_click(button, double)

    def wheel_at(self, x: int, y: int, direction: str, amount: int) -> bool:
        if not win32.cursor_to(x, y):
            return False
        time.sleep(0.03)
        return win32.wheel(direction, amount)

    def drag(self, x1: int, y1: int, x2: int, y2: int) -> bool:
        return win32.drag(x1, y1, x2, y2)

    def covered(self, x: int, y: int, w: WindowInfo | None) -> str:
        """'' if a click at (x, y) reaches `w` (or any app window when w is None); else why not."""
        return win32.covered(x, y, w.hwnd if w else 0, w.pid if w else 0)

    def grab(self, rect: Rect):
        return system.grab(rect)

    def ring(self, rect: Rect, ms: int, colour: str = "") -> bool:
        from . import ring
        return ring.show(rect, ms, colour)

    # ---------------------------------------------------------------- layouts
    def snapshot_layout(self) -> list[dict]:
        out = []
        for w in win32.list_app_windows():
            if not w.exe:
                continue
            self._annotate(w)
            out.append({"app": w.app_name, "exe": w.exe, "placement": win32.get_placement(w.hwnd)})
        return out

    def restore_layout(self, entries: list[dict]) -> dict:
        moved, launched, missing = [], [], []
        current = win32.list_app_windows()
        used: set[int] = set()
        for e in entries:
            exe = (e.get("exe") or "").lower()
            cand = next((w for w in current if w.hwnd not in used and w.exe.lower() == exe), None)
            if cand is None and e.get("app"):
                cand = self.apps.launch(e["app"])
                if cand:
                    launched.append(cand)
            if cand is None:
                missing.append(e.get("app") or os.path.basename(exe))
                continue
            used.add(cand.hwnd)
            moved.append((cand, win32.get_placement(cand.hwnd)))
            win32.set_placement(cand.hwnd, e["placement"])
        return {"moved": moved, "launched": launched, "missing": missing}


for _name in ACTING:
    setattr(WindowsPlatform, _name, _timed(getattr(WindowsPlatform, _name)))
