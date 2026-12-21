"""Browser and music flows driven like a person would: open, focus the search box, type, Enter, pick
the first real result, then check it's actually playing."""

from __future__ import annotations

import os
import re
import subprocess
import time

import win32gui

from ... import timing
from ..base import FlowResult, MediaState, WindowInfo
from . import media, uia, win32
from .apps import AppIndex, chosen_browser

VIEWS = re.compile(r"\b(\d[\d,.]*\s*[KMB]?|no) views?\b", re.I)
AD_WORDS = re.compile(r"\b(sponsored|promoted|ad)\b", re.I)


def _front(hwnd: int) -> bool:
    return win32gui.GetForegroundWindow() == hwnd


def type_guarded(hwnd: int, text: str, chunk: int = 12) -> bool:
    """Type only while the intended window is in front; stop at once if focus moves elsewhere."""
    for i in range(0, len(text), chunk):
        if not _front(hwnd):
            return False
        win32.type_unicode(text[i:i + chunk])
        time.sleep(0.01)
    return _front(hwnd)


def keys_guarded(hwnd: int, keys: list[str]) -> bool:
    if not _front(hwnd):
        return False
    return win32.press(keys)


def wait_playing(app_hint: str, timeout: float = 8.0) -> MediaState | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for s in media.sessions():
            if s.status == "playing" and app_hint.lower() in s.app.lower():
                return s
        time.sleep(0.3)
    return None


class Browser:
    def __init__(self, apps: AppIndex, choice=lambda: "chrome"):
        self.apps = apps
        self.choice = choice            # Settings › Apps › Browser (Chrome unless changed)

    @property
    def exe(self) -> str:
        return chosen_browser(self.choice())[0]

    def open_url(self, url: str, hint: str = "", timeout: float = 10.0) -> WindowInfo | None:
        exe, path = chosen_browser(self.choice())
        before = {w.hwnd: w.title for w in win32.list_app_windows() if not exe or w.process_name == exe}
        timing.sent()
        if path:
            subprocess.Popen([path, url])          # a new tab in that browser (or a new window if it's closed)
        else:
            os.startfile(url)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(0.2)
            fg = win32gui.GetForegroundWindow()
            if not fg or not win32.is_app_window(fg):
                continue
            info = win32.window_info(fg)
            if exe and info.process_name != exe:
                continue
            title = info.title
            if hint:
                ok = hint.lower() in title.lower()
            else:
                ok = (fg not in before or before[fg] != title) and not title.lower().startswith(("new tab", "untitled"))
            if ok:
                info.app_name = "browser"
                return info
        return None

    def close_tab(self, win: WindowInfo, hint: str = "") -> bool:
        if not win32.window_exists(win.hwnd) or not win32.focus(win.hwnd):
            return False
        title = win32gui.GetWindowText(win.hwnd)
        if title != win.title and not (hint and hint.lower() in title.lower()):
            return False  # a different tab is showing now; don't close the wrong one
        return keys_guarded(win.hwnd, ["ctrl", "w"])

    # ------------------------------------------------------------------ YouTube
    def play_youtube(self, query: str) -> FlowResult:
        win = self.open_url("https://www.youtube.com", "YouTube")
        if win is None:
            return FlowResult(False, "I couldn't open YouTube.")
        hwnd = win.hwnd
        box = uia.wait_for(hwnd, ("Edit", "ComboBox"), re.compile(r"^search", re.I), timeout=8)
        if not _front(hwnd) and not win32.focus(hwnd):
            return FlowResult(False, "YouTube lost focus, so I stopped before typing.", window=win)
        if box is not None:
            uia.set_focus(box)
        else:
            keys_guarded(hwnd, ["/"])  # YouTube's shortcut for the search box
        time.sleep(0.2)
        if not (keys_guarded(hwnd, ["ctrl", "a"]) and type_guarded(hwnd, query) and keys_guarded(hwnd, ["enter"])):
            return FlowResult(False, "Focus moved away while I was typing, so I stopped.", window=win)

        link = self._first_video(hwnd, timeout=10)
        if link is None:
            return FlowResult(False, "I searched YouTube but couldn't find a video to play.", window=win)
        el, label = link
        if not uia.invoke(el):
            return FlowResult(False, "I found a video but couldn't open it.", window=win)

        stem = os.path.splitext(self.exe or "chrome.exe")[0]
        playing = wait_playing(stem, timeout=8)
        if playing is None and _front(hwnd):
            keys_guarded(hwnd, ["k"])  # YouTube's play/pause key, in case autoplay was blocked
            playing = wait_playing(stem, timeout=3)
        short = re.split(r"\s+(?:by\s|\d+\s+(?:hours?|minutes?|seconds?)\b|[\d,.]+\s*[KMB]?\s+views)", label)[0]
        if playing and playing.title:
            short = playing.title
        short = short if len(short) <= 70 else short[:67].rstrip() + "…"
        win.title = win32gui.GetWindowText(hwnd)
        if playing:
            return FlowResult(True, f"Playing {short} on YouTube.", True, win)
        return FlowResult(True, f"Opened {short} on YouTube, but I couldn't confirm it's playing.", False, win)

    def _first_video(self, hwnd: int, timeout: float):
        """First organic result: a /watch link with a views count, skipping ads and Shorts."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(0.6)
            try:
                links = uia.find_all(uia.root(hwnd), ("Hyperlink",))
            except Exception:
                continue
            fallback = None
            for el in links:
                url, label = uia.value(el), uia.name(el)
                if "/watch?v=" not in url or "googleadservices" in url or "/shorts/" in url:
                    continue
                if AD_WORDS.search(label) or len(label) < 4:
                    continue
                # prefer a single video; mixes and playlists ("&list=") only if nothing else
                if VIEWS.search(label) and "list=" not in url:
                    return el, label
                if fallback is None or ("list=" in fallback[2] and "list=" not in url):
                    fallback = (el, label, url)
            if fallback and time.monotonic() > deadline - timeout / 2:
                return fallback[0], fallback[1]
        return None

    # ------------------------------------------------------------------ Spotify
    def play_spotify(self, query: str) -> FlowResult:
        wins = self.apps.windows_for("Spotify")
        win = wins[0] if wins else self.apps.launch("Spotify")
        if win is None:
            return FlowResult(False, "I couldn't open Spotify. Is it installed?")
        hwnd = win.hwnd
        if not win32.focus(hwnd):
            return FlowResult(False, "I couldn't bring Spotify to the front.", window=win)
        edit_types = {uia.control_type_id("Edit"), uia.control_type_id("ComboBox")}
        # first contact can take a while: Chromium-based apps build their accessibility tree on demand
        box = uia.wait_for(hwnd, ("Edit", "ComboBox"),
                           re.compile(r"what do you want to (play|listen)|^search", re.I), timeout=15)
        if box is not None:
            uia.set_focus(box)
        else:
            for shortcut in (["ctrl", "k"], ["ctrl", "l"]):
                keys_guarded(hwnd, shortcut)
                time.sleep(0.3)
                if uia.focused_control_type() in edit_types:
                    break
        time.sleep(0.2)
        if uia.focused_control_type() not in edit_types:
            return FlowResult(False, "I couldn't find Spotify's search box.", window=win)
        if not (keys_guarded(hwnd, ["ctrl", "a"]) and type_guarded(hwnd, query) and keys_guarded(hwnd, ["enter"])):
            return FlowResult(False, "Focus moved away while I was typing, so I stopped.", window=win)

        button = self._spotify_top_result(hwnd, query, timeout=10)
        if button is None:
            return FlowResult(False, "I searched Spotify but couldn't find a play button.", window=win)
        label = uia.name(button)
        if not uia.invoke(button):
            return FlowResult(False, "I found it but couldn't press play.", window=win)
        playing = wait_playing("spotify", timeout=8)
        what = re.sub(r"^play\s*", "", label, flags=re.I)[:70] or query
        if playing:
            now = f"{playing.title} by {playing.artist}" if playing.artist else (playing.title or what)
            return FlowResult(True, f"Playing {now} on Spotify.", True, win)
        return FlowResult(True, f"Pressed play on {what}, but Spotify didn't confirm it's playing.", False, win)

    @staticmethod
    def _spotify_top_result(hwnd: int, query: str, timeout: float):
        """The first Play button inside the search-results region (the player bar's Play is outside it)."""
        words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2]
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(0.5)
            try:
                regions = uia.main_landmarks(uia.root(hwnd))
            except Exception:
                continue
            for region in reversed(regions):
                title = uia.name(region).lower()
                if "search" not in title and not any(w in title for w in words):
                    continue  # still showing the previous page
                for b in uia.find_all(region, ("Button",)):
                    n = uia.name(b)
                    # the top result's button is just "Play"; skip auto-generated radio stations
                    if n.lower() == "play" or (n.lower().startswith("play ") and "radio" not in n.lower()):
                        return b
        return None
