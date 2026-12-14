"""Read and fill web forms in the user's own browser through UI Automation.

Chromium browsers (Chrome, Edge, Brave...) expose the page's form controls with their labels, the
`required` flag and password fields. Values are set through UIA patterns, which raise the page's own
input events (so sites built with React and the like see the change) without typing keystrokes or
taking focus. Nothing here submits: pressing a button is a separate call that the executor only makes
after a Review-card click.
"""

from __future__ import annotations

import re
import threading
import time

from ...forms.model import CAPTCHA, Button, Field, Form
from . import uia

ARIA_PROPS = 30102
REQUIRED = 30025
IS_PASSWORD = 30019
AUTOMATION_ID = 30011
OFFSCREEN = 30022
ENABLED = 30010
CONTROLS = ("Edit", "ComboBox", "CheckBox", "RadioButton", "Button", "Document")

_lock = threading.Lock()
_handles: dict[int, dict[str, object]] = {}     # hwnd -> field/button id -> UIA element(s) from the last read


def _prop(el, pid, default=None):
    try:
        return el.GetCurrentPropertyValue(pid)
    except Exception:
        return default


def _aria(el) -> dict[str, str]:
    raw = _prop(el, ARIA_PROPS, "") or ""
    return dict(p.split("=", 1) for p in str(raw).split(";") if "=" in p)


def _pattern(el, pid_name: str, iface: str):
    _, mod = uia._uia()
    try:
        p = el.GetCurrentPattern(getattr(mod, pid_name))
        return p.QueryInterface(getattr(mod, iface)) if p else None
    except Exception:
        return None


def _document(hwnd: int):
    """The page in the front tab (its RootWebArea), not the browser's own toolbar."""
    for el in uia.find_all(uia.root(hwnd), ("Document",)):
        if _prop(el, AUTOMATION_ID) == "RootWebArea" or el.CurrentName:
            return el
    return None


def _group_name(el) -> str:
    """The question a radio button answers: its fieldset legend or radiogroup label."""
    iuia, mod = uia._uia()
    walker = iuia.ControlViewWalker
    try:
        p = walker.GetParentElement(el)
        for _ in range(4):
            if p is None:
                break
            if p.CurrentControlType in (uia.control_type_id("Group"), uia.control_type_id("List")) and p.CurrentName:
                return p.CurrentName
            p = walker.GetParentElement(p)
    except Exception:
        pass
    return ""


def read(hwnd: int, with_options: bool = True) -> Form | None:
    """The form on the front tab, or None if there's no web page there."""
    doc = _document(hwnd)
    if doc is None:
        return None
    title = doc.CurrentName or ""
    url = uia.value(doc)
    fields: list[Field] = []
    buttons: list[Button] = []
    handles: dict[str, object] = {}
    radios: dict[str, Field] = {}
    n = b = 0
    for el in uia.find_all(doc, CONTROLS[:-1]):
        if not _prop(el, ENABLED, True):
            continue
        ct = el.CurrentControlType
        name = re.sub(r"\s*\*\s*$", "", (el.CurrentName or "").strip())   # 'required' is read separately
        aria = _aria(el)
        if ct == uia.control_type_id("Button"):
            if name:
                b += 1
                bid = f"b{b}"
                buttons.append(Button(bid, name))
                handles[bid] = el
            continue
        if ct == uia.control_type_id("RadioButton"):
            group = _group_name(el) or "Choose one"
            f = radios.get(group)
            if f is None:
                n += 1
                f = radios[group] = Field(f"f{n}", group, "radio", required=aria.get("required") == "true",
                                          group=group, checked=False)
                fields.append(f)
                handles[f.id] = []
            f.options.append(name)
            handles[f.id].append(el)
            if aria.get("checked") == "true":
                f.value, f.checked = name, True
            continue
        n += 1
        fid = f"f{n}"
        f = Field(fid, name, required=bool(_prop(el, REQUIRED, False)) or aria.get("required") == "true",
                  invalid=aria.get("invalid") == "true")
        if ct == uia.control_type_id("CheckBox"):
            f.kind, f.checked = "checkbox", aria.get("checked") == "true"
        elif ct == uia.control_type_id("ComboBox"):
            f.kind, f.value = "select", uia.value(el)
            if with_options:
                f.options = _options(el)
        elif _prop(el, IS_PASSWORD, False):
            f.kind = "password"            # never read: the value stays in the page
        else:
            f.kind = "textarea" if aria.get("multiline") == "true" else "text"
            f.value = uia.value(el)
        fields.append(f)
        handles[fid] = el
    with _lock:
        _handles[hwnd] = handles
    page_text = " ".join([title] + [f.label for f in fields] + [x.label for x in buttons])
    return Form(title, url, fields, buttons, captcha=bool(CAPTCHA.search(page_text)) or _has_captcha_frame(doc))


def _has_captcha_frame(doc) -> bool:
    try:
        for el in uia.find_all(doc, ("Pane", "Document", "Group")):
            if CAPTCHA.search(el.CurrentName or ""):
                return True
    except Exception:
        pass
    return False


def _options(combo) -> list[str]:
    """A dropdown's choices. Chromium only lists them while it's open, so open it for a moment."""
    ec = _pattern(combo, "UIA_ExpandCollapsePatternId", "IUIAutomationExpandCollapsePattern")
    if ec is None:
        return []
    try:
        ec.Expand()
        time.sleep(0.25)
        return [o.CurrentName for o in uia.find_all(combo, ("ListItem",)) if o.CurrentName]
    except Exception:
        return []
    finally:
        try:
            ec.Collapse()
        except Exception:
            pass


def _handle(hwnd: int, ref: str):
    with _lock:
        return _handles.get(hwnd, {}).get(ref)


def fill(hwnd: int, ref: str, text: str) -> bool:
    el = _handle(hwnd, ref)
    vp = _pattern(el, "UIA_ValuePatternId", "IUIAutomationValuePattern") if el is not None else None
    if vp is None:
        return False
    try:
        vp.SetValue(text)
    except Exception:
        return False
    time.sleep(0.05)
    if _prop(el, IS_PASSWORD, False):
        return True
    return uia.value(el).strip() == text.strip()


def choose(hwnd: int, ref: str, option: str) -> bool:
    """Pick a dropdown option or a radio button by its words."""
    target = _norm(option)
    el = _handle(hwnd, ref)
    if isinstance(el, list):                 # radio group
        for r in el:
            if _norm(r.CurrentName) == target or (target and target in _norm(r.CurrentName)):
                sp = _pattern(r, "UIA_SelectionItemPatternId", "IUIAutomationSelectionItemPattern")
                if sp is None:
                    return uia.invoke(r)
                sp.Select()
                time.sleep(0.05)
                return bool(sp.CurrentIsSelected)
        return False
    if el is None:
        return False
    ec = _pattern(el, "UIA_ExpandCollapsePatternId", "IUIAutomationExpandCollapsePattern")
    try:
        if ec:
            ec.Expand()
            time.sleep(0.25)
        items = uia.find_all(el, ("ListItem",))
        pick = next((o for o in items if _norm(o.CurrentName) == target), None) or \
            next((o for o in items if target and target in _norm(o.CurrentName)), None)
        if pick is None:
            return False
        sp = _pattern(pick, "UIA_SelectionItemPatternId", "IUIAutomationSelectionItemPattern")
        if sp is None:
            return False
        sp.Select()
        time.sleep(0.15)
    finally:
        if ec:
            try:
                ec.Collapse()
            except Exception:
                pass
    return _norm(uia.value(el)) == _norm(pick.CurrentName)


def tick(hwnd: int, ref: str, on: bool) -> bool:
    el = _handle(hwnd, ref)
    tp = _pattern(el, "UIA_TogglePatternId", "IUIAutomationTogglePattern") if el is not None else None
    if tp is None:
        return False
    try:
        if bool(tp.CurrentToggleState) != on:
            tp.Toggle()
            time.sleep(0.05)
        return bool(tp.CurrentToggleState) == on
    except Exception:
        return False


def press(hwnd: int, ref: str) -> bool:
    el = _handle(hwnd, ref)
    return el is not None and not isinstance(el, list) and uia.invoke(el)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s@.+-]", "", (text or "").lower())).strip()
