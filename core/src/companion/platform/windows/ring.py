"""The highlight ring: a rounded outline around what's about to be clicked, for about 0.6 s, so the
user sees the target and can say "no, the one next to it".

A native window on its own thread: click-through, never activated, always on top, and left out of
screenshots (so it never shows in a crop or a Review card picture). No webview, so it appears within
a frame of being asked and costs nothing while hidden.
"""

from __future__ import annotations

import ctypes
import queue
import threading
from ctypes import wintypes as wt

from ..base import Rect

WM_APP_SHOW = 0x8000 + 41
TIMER_ID = 1
WDA_EXCLUDEFROMCAPTURE = 0x11
CLASS = "CompanionHighlightRing"


def geometry(rect: Rect, scale: float) -> tuple[Rect, int, int]:
    """The ring's outer rectangle, its thickness and its corner radius, in physical pixels."""
    scale = max(1.0, float(scale or 1.0))
    pad, thick, radius = round(4 * scale), max(2, round(3 * scale)), round(10 * scale)
    outer = Rect(rect.left - pad - thick, rect.top - pad - thick, rect.right + pad + thick,
                 rect.bottom + pad + thick)
    return outer, thick, radius


def colour_ref(hex_colour: str) -> int:
    h = (hex_colour or "#38E1FF").lstrip("#")
    try:
        r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except (ValueError, IndexError):
        r, g, b = 0x38, 0xE1, 0xFF
    return r | (g << 8) | (b << 16)


def _scale_at(x: int, y: int) -> float:
    try:
        mon = ctypes.windll.user32.MonitorFromPoint(wt.POINT(x, y), 2)
        dx, dy = wt.UINT(), wt.UINT()
        if ctypes.windll.shcore.GetDpiForMonitor(mon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:
            return dx.value / 96
    except Exception:
        pass
    return 1.0


class Ring:
    def __init__(self) -> None:
        self._jobs: queue.Queue = queue.Queue()
        self._hwnd = 0
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._colour = colour_ref("#38E1FF")
        self._brush = None

    def show(self, rect: Rect, ms: int, colour: str = "") -> bool:
        if not self._start():
            return False
        self._jobs.put((rect, max(150, int(ms) + 150), colour_ref(colour)))
        import win32gui
        try:
            win32gui.PostMessage(self._hwnd, WM_APP_SHOW, 0, 0)
            return True
        except Exception:
            return False

    def _start(self) -> bool:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="highlight-ring", daemon=True)
            self._thread.start()
        return self._ready.wait(3) and bool(self._hwnd)

    def _run(self) -> None:
        import win32api
        import win32con
        import win32gui
        try:
            hinst = win32api.GetModuleHandle(None)
            wc = win32gui.WNDCLASS()
            wc.lpszClassName = CLASS
            wc.hInstance = hinst
            wc.lpfnWndProc = self._proc
            wc.hCursor = 0
            try:
                win32gui.RegisterClass(wc)
            except win32gui.error:
                pass                                   # registered by an earlier ring in this process
            ex = (win32con.WS_EX_TOPMOST | win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE
                  | win32con.WS_EX_TRANSPARENT | win32con.WS_EX_LAYERED)
            hwnd = win32gui.CreateWindowEx(ex, CLASS, "", win32con.WS_POPUP, 0, 0, 1, 1, 0, 0, hinst, None)
            win32gui.SetLayeredWindowAttributes(hwnd, 0, 235, win32con.LWA_ALPHA)
            ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
            self._hwnd = hwnd
        finally:
            self._ready.set()
        if self._hwnd:
            win32gui.PumpMessages()

    def _proc(self, hwnd, msg, wparam, lparam):
        import win32con
        import win32gui
        if msg == WM_APP_SHOW:
            job = None
            while not self._jobs.empty():
                job = self._jobs.get_nowait()
            if job is not None:
                self._place(hwnd, *job)
            return 0
        if msg == win32con.WM_TIMER:
            ctypes.windll.user32.KillTimer(hwnd, TIMER_ID)
            win32gui.ShowWindow(hwnd, win32con.SW_HIDE)
            return 0
        if msg == win32con.WM_NCHITTEST:
            return -1                                  # HTTRANSPARENT: clicks go to what's underneath
        if msg == win32con.WM_MOUSEACTIVATE:
            return 3                                   # MA_NOACTIVATE
        if msg == win32con.WM_ERASEBKGND:
            return 1
        if msg == win32con.WM_PAINT:
            hdc, ps = win32gui.BeginPaint(hwnd)
            brush = win32gui.CreateSolidBrush(self._colour)
            win32gui.FillRect(hdc, win32gui.GetClientRect(hwnd), brush)
            win32gui.DeleteObject(brush)
            win32gui.EndPaint(hwnd, ps)
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

    def _place(self, hwnd, rect: Rect, ms: int, colour: int) -> None:
        import win32con
        import win32gui
        self._colour = colour
        cx, cy = rect.center
        outer, thick, radius = geometry(rect, _scale_at(cx, cy))
        w, h = outer.width, outer.height
        region = win32gui.CreateRoundRectRgn(0, 0, w + 1, h + 1, radius * 2, radius * 2)
        inner = win32gui.CreateRoundRectRgn(thick, thick, w - thick + 1, h - thick + 1,
                                            max(2, (radius - thick) * 2), max(2, (radius - thick) * 2))
        win32gui.CombineRgn(region, region, inner, win32con.RGN_DIFF)
        win32gui.DeleteObject(inner)
        win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, outer.left, outer.top, w, h,
                              win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW)
        win32gui.SetWindowRgn(hwnd, region, True)      # the window owns the region from here
        win32gui.InvalidateRect(hwnd, None, True)
        win32gui.UpdateWindow(hwnd)
        ctypes.windll.user32.SetTimer(hwnd, TIMER_ID, ms, None)


_ring: Ring | None = None


def show(rect: Rect, ms: int, colour: str = "") -> bool:
    global _ring
    if _ring is None:
        _ring = Ring()
    return _ring.show(rect, ms, colour)
