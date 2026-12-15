"""In-memory stand-in for the Windows layer, so executor logic is tested without touching the PC."""

from __future__ import annotations

from pathlib import Path

from companion.platform.base import FlowResult, MediaState, Monitor, Rect, WindowInfo

from fake_forms import FormPlatformMixin

LEFT = Monitor("\\\\.\\DISPLAY1", Rect(-2560, 0, 0, 1600), Rect(-2560, 0, 0, 1528), False)
MAIN = Monitor("\\\\.\\DISPLAY6", Rect(0, 0, 1920, 1080), Rect(0, 0, 1920, 1032), True)


class FakePlatform(FormPlatformMixin):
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
        self.screen = None             # (raw elements, viewport) for screen_elements
        self.page = None               # where a browser's page sits (page_rect)
        self.client = None             # a window's client area (client_rect)
        self.under = None              # what element_at returns
        self.gone: set = set()         # refs whose elements have disappeared
        self.moved: dict = {}          # ref -> where it is now
        self.blocker = ""              # what covered() reports
        self.colours: dict = {}        # Rect -> colour of that part of the screen
        self.picture_colour = (200, 200, 200)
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

    # -- pointing: what's on screen is whatever the test puts in `screen` (raw elements, viewport);
    # see __init__ for `under` (what element_at returns), `gone`, `moved`, `blocker` and `colours`

    def screen_elements(self, win):
        self.calls.append(("screen_elements", win.hwnd))
        if self.screen is None:
            return [], Rect(0, 0, 1920, 1032)
        raw, view = self.screen
        import copy
        fresh = []
        for e in raw:                  # each reading is new objects, as on the real screen
            c = copy.copy(e)
            c.parts = []
            c.ref = e.ref if e.ref is not None else id(e)
            fresh.append(c)
        return fresh, view

    def element_box(self, ref):
        if ref in self.gone:
            return None
        if ref in self.moved:
            return self.moved[ref]
        for e in (self.screen[0] if self.screen else []):
            if (e.ref if e.ref is not None else id(e)) == ref:
                return e.box
        return None

    def element_at(self, x, y):
        return self.under

    def page_rect(self, win):
        return self.page

    def client_rect(self, win):
        return self.client

    def pointer_move(self, x, y):
        self.calls.append(("move", x, y))
        return True

    def click_at(self, x, y, button="left", double=False):
        self.calls.append(("click_at", x, y, button, double))
        return True

    def wheel_at(self, x, y, direction, amount):
        self.calls.append(("wheel_at", x, y, direction, amount))
        return True

    def drag(self, x1, y1, x2, y2):
        self.calls.append(("drag", x1, y1, x2, y2))
        return True

    def covered(self, x, y, win):
        return self.blocker

    def grab(self, rect):
        from PIL import Image
        for r, colour in self.colours.items():
            if r.left <= rect.left and r.top <= rect.top and rect.right <= r.right and rect.bottom <= r.bottom:
                return Image.new("RGB", (max(1, rect.width), max(1, rect.height)), colour)
        return Image.new("RGB", (max(1, rect.width), max(1, rect.height)), self.picture_colour)

    def ring(self, rect, ms, colour=""):
        self.calls.append(("ring", rect.left, rect.top, rect.right, rect.bottom))
        return True

    # -- layouts
    def snapshot_layout(self):
        return [{"app": w.app_name, "exe": w.exe, "monitor": self.where[h].device} for h, w in self.windows.items()]

    def restore_layout(self, entries):
        moved = [(w, self.get_placement(w)) for w in self.windows.values()]
        for w in self.windows.values():
            self.where[w.hwnd] = LEFT
        return {"moved": moved, "launched": [], "missing": []}


# ---------------------------------------------------------------------------- a web form in a browser
def signup_form():
    """Like the society sign-up page in SPEC Part C: details, a dropdown, a password, two boxes."""
    from companion.forms.model import Button, Field, Form
    return Form("Join the Chess Society", "https://society.example.org/join", [
        Field("f1", "Full name", required=True),
        Field("f2", "Email address", required=True),
        Field("f3", "Student ID"),
        Field("f4", "Year of study", "select", required=True, options=["1", "2", "3", "4", "Postgraduate"]),
        Field("f5", "Password", "password", required=True),
        Field("f6", "Send me marketing emails and offers", "checkbox", checked=True),
        Field("f7", "I agree to the terms and conditions", "checkbox", required=True, checked=False),
    ], [Button("b1", "Save draft"), Button("b2", "Join")])


class FakeBrowser:
    """The form page in a fake Chrome window. `on_submit` says what pressing the submit button does:
    'next' (a thank-you page), 'invalid' (the site rejects a field), 'captcha' or 'nothing'."""

    def __init__(self, platform: "FakePlatform", form=None, on_submit: str = "next"):
        self.platform = platform
        self.form = form or signup_form()
        self.on_submit = on_submit
        self.pressed: list[str] = []
        self.window = platform.add_window("Join the Chess Society - Google Chrome", "C:\\Chrome\\chrome.exe",
                                          "Google Chrome", MAIN)
        platform.browser = self

    def field(self, fid):
        return next(f for f in self.form.fields if f.id == fid)
