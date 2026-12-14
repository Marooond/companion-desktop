"""Thin UI Automation helpers (read the accessibility tree of any app, including Chrome pages)."""

from __future__ import annotations

import re
import time
from typing import Iterable

_cache = {}

VALUE_PROPERTY = 30045          # UIA_ValueValuePropertyId (a link's URL in Chromium)
LANDMARK_PROPERTY = 30157       # UIA_LandmarkTypePropertyId
MAIN_LANDMARK = 80002           # UIA_MainLandmarkTypeId
INVOKE_PATTERN = 10000
LEGACY_PATTERN = 10018


def _uia():
    if "iuia" not in _cache:
        from pywinauto.uia_defines import IUIA
        iu = IUIA()
        _cache["iuia"], _cache["mod"] = iu.iuia, iu.UIA_dll
    return _cache["iuia"], _cache["mod"]


def control_type_id(name: str) -> int:
    _, mod = _uia()
    return getattr(mod, f"UIA_{name}ControlTypeId")


def root(hwnd: int):
    iuia, _ = _uia()
    return iuia.ElementFromHandle(hwnd)


def find_all(scope_el, control_types: Iterable[str]):
    iuia, mod = _uia()
    conds = [iuia.CreatePropertyCondition(mod.UIA_ControlTypePropertyId, control_type_id(c)) for c in control_types]
    cond = conds[0]
    for c in conds[1:]:
        cond = iuia.CreateOrCondition(cond, c)
    arr = scope_el.FindAll(mod.TreeScope_Descendants, cond)
    return [arr.GetElement(i) for i in range(arr.Length)] if arr else []


def name(el) -> str:
    try:
        return el.CurrentName or ""
    except Exception:
        return ""


def value(el) -> str:
    try:
        v = el.GetCurrentPropertyValue(VALUE_PROPERTY)
        return v if isinstance(v, str) else ""
    except Exception:
        return ""


def main_landmarks(scope_el) -> list:
    iuia, mod = _uia()
    cond = iuia.CreatePropertyCondition(LANDMARK_PROPERTY, MAIN_LANDMARK)
    try:
        arr = scope_el.FindAll(mod.TreeScope_Descendants, cond)
        return [arr.GetElement(i) for i in range(arr.Length)] if arr else []
    except Exception:
        return []


def main_landmark(scope_el):
    found = main_landmarks(scope_el)
    return found[-1] if found else None  # innermost / last is the page content


def wait_for(hwnd: int, control_types: Iterable[str], pattern: re.Pattern, timeout: float = 5.0,
             exclude: re.Pattern | None = None, scope: str = "window"):
    """First element of the given types whose name matches, waiting for the page to build its tree."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            base = root(hwnd)
            if scope == "main":
                base = main_landmark(base) or base
            for el in find_all(base, control_types):
                n = name(el)
                if pattern.search(n) and not (exclude and exclude.search(n)):
                    return el
        except Exception:
            pass
        if time.monotonic() > deadline:
            return None
        time.sleep(0.4)


def focused_control_type() -> int | None:
    iuia, _ = _uia()
    try:
        return iuia.GetFocusedElement().CurrentControlType
    except Exception:
        return None


def invoke(el) -> bool:
    """Press a link/button through accessibility; falls back to a real click at its centre."""
    _, mod = _uia()
    try:
        pat = el.GetCurrentPattern(INVOKE_PATTERN)
        if pat:
            pat.QueryInterface(mod.IUIAutomationInvokePattern).Invoke()
            return True
    except Exception:
        pass
    try:
        pat = el.GetCurrentPattern(LEGACY_PATTERN)
        if pat:
            pat.QueryInterface(mod.IUIAutomationLegacyIAccessiblePattern).DoDefaultAction()
            return True
    except Exception:
        pass
    return click_centre(el)


def click_centre(el) -> bool:
    import win32api

    from . import win32
    try:
        r = el.CurrentBoundingRectangle
        x, y = (r.left + r.right) // 2, (r.top + r.bottom) // 2
    except Exception:
        return False
    old = win32api.GetCursorPos()
    win32api.SetCursorPos((x, y))
    ok = win32.mouse_click("left")
    time.sleep(0.05)
    win32api.SetCursorPos(old)
    return ok


def set_focus(el) -> bool:
    try:
        el.SetFocus()
        return True
    except Exception:
        return click_centre(el)
