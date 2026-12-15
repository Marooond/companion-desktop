"""Low-level Win32: windows, monitors, focus, placement, keyboard and mouse input."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import time

import psutil
import win32api
import win32con
import win32gui
import win32process

from ..base import Monitor, Rect, WindowInfo

user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi
kernel32 = ctypes.windll.kernel32

OWN_PIDS: set[int] = {os.getpid()}

SKIP_CLASSES = {
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow",
    "Xaml_WindowedPopupClass", "TopLevelWindowForOverflowXamlIsland", "NotifyIconOverflowWindow",
    "tooltips_class32", "Shell_InputSwitchTopLevelWindow", "XamlExplorerHostIslandWindow",
    "ForegroundStaging", "MultitaskingViewFrame", "TaskListThumbnailWnd",
}

DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14


def enable_dpi_awareness() -> None:
    """Work in physical pixels on every monitor (must run before any window is created)."""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
    except (AttributeError, OSError):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (AttributeError, OSError):
            user32.SetProcessDPIAware()


# ---------------------------------------------------------------------------- window queries
def _is_cloaked(hwnd: int) -> bool:
    val = ctypes.c_int(0)
    dwmapi.DwmGetWindowAttribute(wt.HWND(hwnd), DWMWA_CLOAKED, ctypes.byref(val), ctypes.sizeof(val))
    return val.value != 0


def _pid(hwnd: int) -> int:
    return win32process.GetWindowThreadProcessId(hwnd)[1]


def is_app_window(hwnd: int) -> bool:
    try:
        if not hwnd or not win32gui.IsWindowVisible(hwnd):
            return False
        if win32gui.GetWindow(hwnd, win32con.GW_OWNER):
            return False
        ex = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
        if ex & win32con.WS_EX_TOOLWINDOW and not ex & win32con.WS_EX_APPWINDOW:
            return False
        if _is_cloaked(hwnd) or not win32gui.GetWindowText(hwnd):
            return False
        if win32gui.GetClassName(hwnd) in SKIP_CLASSES:
            return False
        return _pid(hwnd) not in OWN_PIDS
    except win32gui.error:
        return False


def _exe_for(hwnd: int, pid: int) -> str:
    try:
        exe = psutil.Process(pid).exe()
    except (psutil.Error, OSError):
        return ""
    if exe.lower().endswith("applicationframehost.exe"):
        # Store apps: the real app is a child window owned by another process
        found: list[int] = []

        def cb(child, _):
            cpid = _pid(child)
            if cpid != pid:
                found.append(cpid)
                return False
            return True
        try:
            win32gui.EnumChildWindows(hwnd, cb, None)
        except win32gui.error:
            pass
        if found:
            try:
                return psutil.Process(found[0]).exe()
            except (psutil.Error, OSError):
                pass
    return exe


def window_info(hwnd: int) -> WindowInfo:
    pid = _pid(hwnd)
    return WindowInfo(hwnd, win32gui.GetWindowText(hwnd), pid, _exe_for(hwnd, pid))


def list_app_windows() -> list[WindowInfo]:
    """Visible top-level app windows in z-order (front first), excluding our own."""
    hwnds: list[int] = []
    win32gui.EnumWindows(lambda h, _: hwnds.append(h) or True, None)
    return [window_info(h) for h in hwnds if is_app_window(h)]


def is_minimised(hwnd: int) -> bool:
    return bool(win32gui.IsIconic(hwnd))


def active_window() -> WindowInfo | None:
    """The window the user means by "this": the foreground app window, or the one just behind ours."""
    fg = win32gui.GetForegroundWindow()
    if is_app_window(fg) and not is_minimised(fg):
        return window_info(fg)
    for w in list_app_windows():
        if not is_minimised(w.hwnd):
            return w
    return None


def recent_windows(n: int) -> list[WindowInfo]:
    return [w for w in list_app_windows() if not is_minimised(w.hwnd)][:n]


def window_exists(hwnd: int) -> bool:
    return bool(win32gui.IsWindow(hwnd))


def frame_rect(hwnd: int) -> Rect:
    """Visible bounds (without Windows 11's invisible resize borders)."""
    r = wt.RECT()
    if dwmapi.DwmGetWindowAttribute(wt.HWND(hwnd), DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) == 0:
        return Rect(r.left, r.top, r.right, r.bottom)
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    return Rect(left, top, right, bottom)


def client_rect(hwnd: int) -> Rect | None:
    """The window's client area (inside its frame) in screen pixels."""
    try:
        left, top, right, bottom = win32gui.GetClientRect(hwnd)
        x, y = win32gui.ClientToScreen(hwnd, (left, top))
        return Rect(x, y, x + (right - left), y + (bottom - top))
    except Exception:
        return None


# ---------------------------------------------------------------------------- monitors
def _monitor_from_handle(hmon) -> Monitor:
    info = win32api.GetMonitorInfo(hmon)
    return Monitor(info["Device"], Rect(*info["Monitor"]), Rect(*info["Work"]), bool(info["Flags"] & 1))


def monitors() -> list[Monitor]:
    return [_monitor_from_handle(h) for h, _, _ in win32api.EnumDisplayMonitors()]


def monitor_of_window(hwnd: int) -> Monitor:
    return _monitor_from_handle(win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST))


def cursor_monitor() -> Monitor:
    return _monitor_from_handle(win32api.MonitorFromPoint(win32api.GetCursorPos(), win32con.MONITOR_DEFAULTTONEAREST))


# ---------------------------------------------------------------------------- placement
def get_placement(hwnd: int) -> tuple:
    return win32gui.GetWindowPlacement(hwnd)


def set_placement(hwnd: int, placement) -> bool:
    flags, show, pmin, pmax, normal = placement
    try:
        win32gui.SetWindowPlacement(hwnd, (flags, show, tuple(pmin), tuple(pmax), tuple(normal)))
        return True
    except win32gui.error:
        return False


def _set_frame(hwnd: int, target: Rect) -> bool:
    flags = win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE
    win32gui.SetWindowPos(hwnd, 0, target.left, target.top, target.width, target.height, flags)
    # compensate for invisible borders so the visible edge lands exactly on target
    wl, wt_, wr, wb = win32gui.GetWindowRect(hwnd)
    f = frame_rect(hwnd)
    dl, dt, dr, db = f.left - wl, f.top - wt_, wr - f.right, wb - f.bottom
    win32gui.SetWindowPos(hwnd, 0, target.left - dl, target.top - dt,
                          target.width + dl + dr, target.height + dt + db, flags)
    got = frame_rect(hwnd)
    return all(abs(a - b) <= 10 for a, b in zip(
        (got.left, got.top, got.right, got.bottom), (target.left, target.top, target.right, target.bottom)))


def move_to_monitor(hwnd: int, mon: Monitor, maximise: bool = True) -> bool:
    was_max = bool(user32.IsZoomed(hwnd))
    if is_minimised(hwnd) or was_max:
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    cur = monitor_of_window(hwnd)
    f = frame_rect(hwnd)
    w, h = min(f.width, mon.work.width), min(f.height, mon.work.height)
    x = mon.work.left + max(0, min(f.left - cur.work.left, mon.work.width - w))
    y = mon.work.top + max(0, min(f.top - cur.work.top, mon.work.height - h))
    _set_frame(hwnd, Rect(x, y, x + w, y + h))
    if maximise or was_max:
        win32gui.ShowWindow(hwnd, win32con.SW_MAXIMIZE)
    return monitor_of_window(hwnd).device == mon.device


SNAP = {
    "left": (0, 0, .5, 1), "right": (.5, 0, 1, 1), "top": (0, 0, 1, .5), "bottom": (0, .5, 1, 1),
    "top-left": (0, 0, .5, .5), "top-right": (.5, 0, 1, .5),
    "bottom-left": (0, .5, .5, 1), "bottom-right": (.5, .5, 1, 1),
}


def snap(hwnd: int, mon: Monitor, position: str) -> bool:
    fx1, fy1, fx2, fy2 = SNAP[position]
    w = mon.work
    target = Rect(w.left + round(w.width * fx1), w.top + round(w.height * fy1),
                  w.left + round(w.width * fx2), w.top + round(w.height * fy2))
    if is_minimised(hwnd) or user32.IsZoomed(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    ok = _set_frame(hwnd, target)
    focus(hwnd)
    return ok


def set_state(hwnd: int, state: str) -> bool:
    cmd = {"minimise": win32con.SW_MINIMIZE, "maximise": win32con.SW_MAXIMIZE, "restore": win32con.SW_RESTORE}[state]
    win32gui.ShowWindow(hwnd, cmd)
    time.sleep(0.15)
    if state == "minimise":
        return is_minimised(hwnd)
    if state == "maximise":
        return bool(user32.IsZoomed(hwnd))
    return not is_minimised(hwnd)


# ---------------------------------------------------------------------------- focus & close
def focus(hwnd: int) -> bool:
    if is_minimised(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    if win32gui.GetForegroundWindow() == hwnd:
        return True
    try:
        win32gui.SetForegroundWindow(hwnd)
    except win32gui.error:
        # Windows only lets the foreground process hand focus over; borrow its input queue briefly
        fg = win32gui.GetForegroundWindow()
        fg_thread = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
        me = kernel32.GetCurrentThreadId()
        if fg_thread and fg_thread != me:
            user32.AttachThreadInput(me, fg_thread, True)
            try:
                win32gui.BringWindowToTop(hwnd)
                try:
                    win32gui.SetForegroundWindow(hwnd)
                except win32gui.error:
                    pass
            finally:
                user32.AttachThreadInput(me, fg_thread, False)
    for _ in range(20):
        if win32gui.GetForegroundWindow() == hwnd:
            return True
        time.sleep(0.025)
    return False


def _owned_popup(hwnd: int, pid: int) -> bool:
    found = []

    def cb(h, _):
        if h != hwnd and win32gui.IsWindowVisible(h) and _pid(h) == pid and (
                win32gui.GetWindow(h, win32con.GW_OWNER) == hwnd or win32gui.GetClassName(h) == "#32770"):
            found.append(h)
        return True
    win32gui.EnumWindows(cb, None)
    return bool(found)


def close(hwnd: int, wait: float = 3.0) -> str:
    """Polite close (never force-kill), so apps can ask about unsaved work.
    Returns closed | prompting | still_open."""
    pid = _pid(hwnd)
    win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd):
            return "closed"
        if _owned_popup(hwnd, pid):
            return "prompting"
        time.sleep(0.1)
    return "still_open"


# ---------------------------------------------------------------------------- input
INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x2, 0x4
MOUSEEVENTF = {"left": (0x2, 0x4), "right": (0x8, 0x10), "middle": (0x20, 0x40)}
MOUSEEVENTF_WHEEL, MOUSEEVENTF_HWHEEL = 0x800, 0x1000

ULONG_PTR = ctypes.c_size_t


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


def _send(inputs: list[INPUT]) -> bool:
    arr = (INPUT * len(inputs))(*inputs)
    return user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)) == len(inputs)


def _key(vk: int, up: bool = False, scan: int = 0, unicode: bool = False) -> INPUT:
    flags = (KEYEVENTF_KEYUP if up else 0)
    if unicode:
        flags |= KEYEVENTF_UNICODE
    elif vk in EXTENDED:
        flags |= KEYEVENTF_EXTENDEDKEY
    i = INPUT(type=INPUT_KEYBOARD)
    i.u.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    return i


VK = {
    "ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "enter": 0x0D, "esc": 0x1B, "tab": 0x09,
    "space": 0x20, "backspace": 0x08, "delete": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "printscreen": 0x2C, "capslock": 0x14, "plus": 0xBB, "minus": 0xBD, "comma": 0xBC,
    "period": 0xBE, "slash": 0xBF, "/": 0xBF,
    "media_play_pause": 0xB3, "media_next": 0xB0, "media_prev": 0xB1, "media_stop": 0xB2,
}
VK.update({f"f{i}": 0x6F + i for i in range(1, 13)})
EXTENDED = {0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x5B, 0x2C}


def vk_for(key: str) -> int:
    if key in VK:
        return VK[key]
    if len(key) == 1 and key.isalnum():
        return ord(key.upper())
    raise ValueError(f"unknown key {key!r}")


def press(keys: list[str]) -> bool:
    """Press a chord: modifiers down, main key down/up, modifiers up."""
    vks = [vk_for(k) for k in keys]
    seq = [_key(v) for v in vks] + [_key(v, up=True) for v in reversed(vks)]
    return _send(seq)


def type_unicode(text: str) -> bool:
    seq: list[INPUT] = []
    for ch in text:
        if ch == "\n":
            seq += [_key(VK["enter"]), _key(VK["enter"], up=True)]
            continue
        units = ch.encode("utf-16-le")
        for i in range(0, len(units), 2):
            code = int.from_bytes(units[i:i + 2], "little")
            seq += [_key(0, scan=code, unicode=True), _key(0, up=True, scan=code, unicode=True)]
    return _send(seq) if seq else True


def wheel(direction: str, clicks: int) -> bool:
    i = INPUT(type=INPUT_MOUSE)
    delta = 120 * clicks * (1 if direction in ("up", "right") else -1)
    flag = MOUSEEVENTF_HWHEEL if direction in ("left", "right") else MOUSEEVENTF_WHEEL
    i.u.mi = MOUSEINPUT(0, 0, ctypes.c_uint32(delta).value, flag, 0, 0)
    return _send([i])


def mouse_click(button: str = "left", double: bool = False) -> bool:
    down, up = MOUSEEVENTF[button]
    seq = []
    for _ in range(2 if double else 1):
        for flag in (down, up):
            i = INPUT(type=INPUT_MOUSE)
            i.u.mi = MOUSEINPUT(0, 0, 0, flag, 0, 0)
            seq.append(i)
    return _send(seq)


def cursor_to(x: int, y: int) -> bool:
    return bool(user32.SetCursorPos(int(x), int(y)))


def _mouse(flag: int) -> INPUT:
    i = INPUT(type=INPUT_MOUSE)
    i.u.mi = MOUSEINPUT(0, 0, 0, flag, 0, 0)
    return i


def drag(x1: int, y1: int, x2: int, y2: int, steps: int = 14) -> bool:
    """Press at one point, move there in small steps (apps need to see the movement), release."""
    move = 0x0001
    if not cursor_to(x1, y1):
        return False
    time.sleep(0.04)
    down, up = MOUSEEVENTF["left"]
    if not _send([_mouse(down)]):
        return False
    try:
        time.sleep(0.08)
        for i in range(1, steps + 1):
            cursor_to(x1 + (x2 - x1) * i // steps, y1 + (y2 - y1) * i // steps)
            _send([_mouse(move)])
            time.sleep(0.02)
        time.sleep(0.08)
    finally:
        ok = _send([_mouse(up)])
    return ok


def covered(x: int, y: int, hwnd: int = 0, pid: int = 0) -> str:
    """'' if a click at (x, y) lands on the window we mean (or its popups); else what's in the way."""
    hit = win32gui.WindowFromPoint((int(x), int(y)))
    if not hit:
        return "Nothing's there to click."
    top = win32gui.GetAncestor(hit, win32con.GA_ROOT)
    owner = _pid(top)
    if owner in OWN_PIDS:
        return "My orb or message box is over that spot. Move the orb, or click it yourself."
    if not win32gui.IsWindowEnabled(top):
        # A modal dialog disables its owner: a click on the owner is swallowed, so say so.
        title = win32gui.GetWindowText(top) or "That window"
        return f"“{title[:40]}” has a dialog open that blocks clicks. Close it first."
    if not hwnd:
        return ""
    if top == hwnd or (pid and owner == pid):
        return ""
    title = win32gui.GetWindowText(top) or "another window"
    return f"“{title[:40]}” is in front of it."


def window_under_cursor_pid() -> int:
    hwnd = win32gui.WindowFromPoint(win32api.GetCursorPos())
    return _pid(win32gui.GetAncestor(hwnd, win32con.GA_ROOT)) if hwnd else 0


def lock_workstation() -> None:
    user32.LockWorkStation()
