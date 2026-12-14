"""What's on screen in any window, through UI Automation: one cached call for every visible control
with its kind, name, rectangle and value, so even a big page reads in one round trip. Works for any
app that reports its parts (Explorer, Settings, Spotify, Office, Chromium pages)."""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes as wt

from ...perception.model import Element
from ..base import Rect
from . import uia, win32

MAX_RAW = 2000
MAX_TEXT = 160
ROLES = {
    "Button": "button", "SplitButton": "button", "Hyperlink": "link", "Image": "image", "ListItem": "item",
    "DataItem": "item", "TreeItem": "item", "MenuItem": "menuitem", "TabItem": "tab", "CheckBox": "checkbox",
    "RadioButton": "radio", "ComboBox": "combobox", "Edit": "input", "Slider": "slider", "Text": "text",
}
ACTIONABLE_TYPES = ("Button", "SplitButton", "Hyperlink", "ListItem", "DataItem", "TreeItem", "MenuItem", "TabItem",
                    "CheckBox", "RadioButton", "ComboBox", "Edit", "Slider")
_ids: dict[int, str] = {}


def _role_table() -> dict[int, str]:
    if not _ids:
        for name, role in ROLES.items():
            _ids[uia.control_type_id(name)] = role
    return _ids


def _rect(r) -> Rect:
    return Rect(int(r.left), int(r.top), int(r.right), int(r.bottom))


def _view(hwnd: int) -> Rect:
    """The part of the window that's on a screen."""
    frame = win32.frame_rect(hwnd)
    mon = win32.monitor_of_window(hwnd).rect
    left, top = max(frame.left, mon.left), max(frame.top, mon.top)
    right, bottom = min(frame.right, mon.right), min(frame.bottom, mon.bottom)
    return Rect(left, top, right, bottom) if right > left and bottom > top else frame


def collect(hwnd: int, browser: bool = False) -> tuple[list[Element], Rect]:
    """Everything visible in the window. Chromium builds a page's tree only once something asks for
    it, so the first read of a browser can come back with just its toolbar: wait a moment for it."""
    found, view = _collect(hwnd)
    if not browser:
        return found, view
    page = _page_rect(hwnd)
    if page is None:
        return found, view
    warm = time.monotonic() - _last_read.get(hwnd, -1e9) < WARM_S
    deadline = time.monotonic() + 1.5
    count = sum(1 for e in found if _inside(e.box, page))
    # the page's tree may still be filling in: read again until it stops growing
    while time.monotonic() < deadline and (count == 0 or not warm):
        time.sleep(0.25)
        again, view2 = _collect(hwnd)
        more = sum(1 for e in again if _inside(e.box, page))
        if more <= count and count > 0:
            break
        found, view, count = again, view2, more
    _last_read[hwnd] = time.monotonic()
    return found, view


WARM_S = 60                       # a window read this recently has its tree built
_last_read: dict[int, float] = {}


def _inside(r: Rect, page: Rect) -> bool:
    cx, cy = r.center
    return page.left <= cx < page.right and page.top <= cy < page.bottom


def _page_rect(hwnd: int) -> Rect | None:
    try:
        docs = uia.find_all(uia.root(hwnd), ("Document",))
        rects = [_rect(d.CurrentBoundingRectangle) for d in docs]
        rects = [r for r in rects if r.width > 50 and r.height > 50]
        return max(rects, key=lambda r: r.width * r.height) if rects else None
    except Exception:
        return None


def _collect(hwnd: int) -> tuple[list[Element], Rect]:
    iuia, mod = uia._uia()
    roles = _role_table()
    root = iuia.ElementFromHandle(hwnd)
    cache = iuia.CreateCacheRequest()
    for pid in (mod.UIA_ControlTypePropertyId, mod.UIA_NamePropertyId, mod.UIA_BoundingRectanglePropertyId,
                uia.VALUE_PROPERTY):
        cache.AddProperty(pid)
    kinds = [iuia.CreatePropertyCondition(mod.UIA_ControlTypePropertyId, cid) for cid in roles]
    cond = kinds[0]
    for k in kinds[1:]:
        cond = iuia.CreateOrCondition(cond, k)
    cond = iuia.CreateAndCondition(cond, iuia.CreatePropertyCondition(mod.UIA_IsOffscreenPropertyId, False))
    arr = root.FindAllBuildCache(mod.TreeScope_Descendants, cond, cache)
    out: list[Element] = []
    n = min(arr.Length, MAX_RAW) if arr else 0
    for i in range(n):
        try:
            el = arr.GetElement(i)
            role = roles.get(el.CachedControlType)
            if role is None:
                continue
            name = " ".join((el.CachedName or "").split())
            if role == "text" and (not name or len(name) > MAX_TEXT):
                continue
            value = el.GetCachedPropertyValue(uia.VALUE_PROPERTY)
            out.append(Element(role, name[:300], _rect(el.CachedBoundingRectangle),
                               value=value[:500] if isinstance(value, str) else "", ref=el))
        except Exception:
            continue
    return out, _view(hwnd)


def box_of(ref) -> Rect | None:
    """Where an element is now, or None if it's gone or off screen."""
    try:
        if ref.CurrentIsOffscreen:
            return None
        r = _rect(ref.CurrentBoundingRectangle)
        return r if r.width > 0 and r.height > 0 else None
    except Exception:
        return None


def at_point(x: int, y: int) -> Element | None:
    """What's under a point: the nearest clickable thing around it (a label inside a button is the button)."""
    iuia, mod = uia._uia()
    roles = _role_table()
    try:
        el = iuia.ElementFromPoint(wt.POINT(x, y))
    except Exception:
        return None
    walker = iuia.RawViewWalker
    first = None
    for _ in range(6):
        if el is None:
            break
        try:
            role = roles.get(el.CurrentControlType)
            if role is not None:
                name = " ".join((el.CurrentName or "").split())
                value = el.GetCurrentPropertyValue(uia.VALUE_PROPERTY)
                found = Element(role, name[:300], _rect(el.CurrentBoundingRectangle),
                                value=value if isinstance(value, str) else "", ref=el)
                if first is None:
                    first = found
                if role not in ("text", "image"):
                    if not found.name and first is not None and first.name:
                        found.name = first.name
                    return found
            el = walker.GetParentElement(el)
        except Exception:
            break
    return first


def cursor_to(x: int, y: int) -> bool:
    return bool(ctypes.windll.user32.SetCursorPos(int(x), int(y)))
