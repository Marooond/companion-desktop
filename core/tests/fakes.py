"""In-memory stand-in for the Windows layer, so executor logic is tested without touching the PC."""

from __future__ import annotations

from pathlib import Path

from companion.platform.base import FlowResult, MediaState, Monitor, Rect, WindowInfo

LEFT = Monitor("\\\\.\\DISPLAY1", Rect(-2560, 0, 0, 1600), Rect(-2560, 0, 0, 1528), False)
MAIN = Monitor("\\\\.\\DISPLAY6", Rect(0, 0, 1920, 1080), Rect(0, 0, 1920, 1032), True)


class FakePlatform:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.calls: list[tuple] = []
        self.volume, self.muted = 50, False
        self.media = MediaState("paused", "Song", "Artist", "Spotify")
        self.radios = {"wifi": True, "bluetooth": False}
        self.brightness = [80, 60]
        self._monitors = [LEFT, MAIN]
        self.windows: dict[int, WindowInfo] = {}
        self.where: dict[int, Monitor] = {}
        self.placement: dict[int, str] = {}
        self.order: list[int] = []
        self.foreground_ok = True
        self.close_result = "closed"
        self._next = 100
        self.add_window("Untitled - Notepad", "C:\\Windows\\notepad.exe", "Notepad", MAIN)

    def refresh_apps(self):
        from companion.router import AppEntry
        return [AppEntry("Notepad", app_id="notepad", exe="notepad.exe"),
                AppEntry("Spotify", app_id="spotify", exe="spotify.exe")]

    # -- helpers for tests
    def add_window(self, title, exe, app, monitor) -> WindowInfo:
        self._next += 1
        w = WindowInfo(self._next, title, 1000 + self._next, exe, app)
        self.windows[w.hwnd] = w
        self.where[w.hwnd] = monitor
        self.placement[w.hwnd] = "normal"
        self.order.insert(0, w.hwnd)
        return w

    # -- apps / windows
    def find_app_windows(self, app):
        return [self.windows[h] for h in self.order if self.windows[h].app_name == app]

    def launch_app(self, app):
        self.calls.append(("launch", app))
        return self.add_window(app, f"C:\\Apps\\{app}.exe", app, MAIN)

    def relaunch(self, exe):
        self.calls.append(("relaunch", exe))
        return True

    def active_window(self):
        return self.windows[self.order[0]] if self.order else None

    def recent_windows(self, n):
        return [self.windows[h] for h in self.order[:n]]

    def window_exists(self, win):
        return win.hwnd in self.windows

    def monitors(self):
        return list(self._monitors)

    def cursor_monitor(self):
        return MAIN

    def window_monitor(self, win):
        return self.where.get(win.hwnd)

    def window_rect(self, win):
        return self.where[win.hwnd].work

    def get_placement(self, win):
        return (self.where[win.hwnd], self.placement[win.hwnd])

    def set_placement(self, win, pl):
        self.where[win.hwnd], self.placement[win.hwnd] = pl
        return True

    def move_to_monitor(self, win, mon):
        self.where[win.hwnd] = mon
        self.placement[win.hwnd] = "maximised"
        return True

    def snap(self, win, mon, pos):
        self.where[win.hwnd] = mon
        self.placement[win.hwnd] = f"snap-{pos}"
        return True

    def set_window_state(self, win, state):
        self.placement[win.hwnd] = state
        return True

    def show_desktop(self):
        self.calls.append(("show_desktop",))

    def focus(self, win):
        self.order.remove(win.hwnd)
        self.order.insert(0, win.hwnd)
        return True

    def close_window(self, win):
        if self.close_result == "closed":
            self.windows.pop(win.hwnd, None)
            self.order.remove(win.hwnd)
        return self.close_result

    # -- browser
    def open_url(self, url, hint):
        self.calls.append(("open_url", url))
        return self.add_window(f"{hint} - Google Chrome", "C:\\chrome.exe", "Google Chrome", MAIN)

    def close_tab(self, win, hint):
        self.calls.append(("close_tab", win.hwnd))
        return True

    def play_youtube(self, q):
        self.calls.append(("play_youtube", q))
        self.media = MediaState("playing", q, "", "Chrome")
        return FlowResult(True, f"Playing {q} on YouTube.", True)

    def play_spotify(self, q):
        self.calls.append(("play_spotify", q))
        self.media = MediaState("playing", q, "", "Spotify")
        win = (self.find_app_windows("Spotify") or [None])[0] or self.launch_app("Spotify")
        self.focus(win)
        return FlowResult(True, f"Playing {q} on Spotify.", True, window=win)

    # -- media
    def media_state(self):
        return self.media

    def media_command(self, action):
        self.calls.append(("media", action))
        if action == "play":
            self.media.status = "playing"
        elif action == "pause":
            self.media.status = "paused"
        return self.media

    def get_volume(self):
        return self.volume, self.muted

    def set_volume(self, v):
        self.volume = v

    def set_mute(self, m):
        self.muted = m

    # -- system
    def lock(self):
        self.calls.append(("lock",))

    def get_radio(self, kind):
        return self.radios.get(kind)

    def set_radio(self, kind, on):
        self.radios[kind] = on
        return True

    def get_brightness(self):
        return list(self.brightness)

    def set_brightness(self, levels):
        self.brightness = list(levels)

    def capture(self, rect):
        p = self.tmp / f"shot{len(self.calls)}.png"
        p.write_bytes(b"png")
        self.calls.append(("capture", rect))
        return p

    def copy_image(self, path):
        return True

    def recycle(self, path):
        path.unlink()
        return True

    def notify(self, title, body):
        self.calls.append(("notify", title, body))

    # -- input
    def send_keys(self, keys, win):
        self.calls.append(("keys", tuple(keys), win.hwnd))
        return self.foreground_ok

    def type_text(self, text, win):
        self.calls.append(("type", text, win.hwnd))
        return self.foreground_ok

    def scroll(self, direction, amount, win):
        self.calls.append(("scroll", direction, amount))
        return True

    def click(self, button, double):
        self.calls.append(("click", button, double))
        return True

    # -- layouts
    def snapshot_layout(self):
        return [{"app": w.app_name, "exe": w.exe, "monitor": self.where[h].device} for h, w in self.windows.items()]

    def restore_layout(self, entries):
        moved = [(w, self.get_placement(w)) for w in self.windows.values()]
        for w in self.windows.values():
            self.where[w.hwnd] = LEFT
        return {"moved": moved, "launched": [], "missing": []}
