"""Which element does the user mean? Claude turns the words into a selector; this picks the element.

Selector forms (one dict, or just an id such as "e12"):
  {"id": "e12"}                                    an element from the list
  {"group": 1, "row": 2, "col": 3}                 second row, third place (negative counts from the end)
  {"group": 1, "index": 5}                         the fifth one in reading order (-1: the last)
  {"from": "last" | "e12", "dir": "before" | "after" | "left" | "right" | "above" | "below", "steps": 1}
  {"group": 1, "pick": "cheapest" | "dearest" | "best_rated" | "most_reviews"}
  {"group": 1, "colour": "red"}                    the one whose picture is most that colour
  {"text": "sony"}                                 the one whose text matches best
`group` defaults to the group of the last target, else the main group.
"""

from __future__ import annotations

import colorsys
from collections import Counter
from typing import Any, Callable

from rapidfuzz import fuzz

from ..platform.base import Rect
from .model import Element, Group, Snapshot, overlap_x, overlap_y

PICKS = ("cheapest", "dearest", "best_rated", "most_reviews")
DIRS = ("before", "after", "left", "right", "above", "below")
COLOURS = ("red", "orange", "yellow", "green", "blue", "purple", "pink", "brown", "black", "white", "grey")
SYNONYMS = {"gray": "grey", "navy": "blue", "cyan": "blue", "teal": "green", "violet": "purple", "lilac": "purple",
            "magenta": "pink", "gold": "yellow", "golden": "yellow", "beige": "brown", "tan": "brown",
            "silver": "grey", "maroon": "red", "crimson": "red", "turquoise": "blue", "lime": "green"}
MIN_SHARE = 0.12


class NoMatch(ValueError):
    """The selector doesn't pick anything; the message says why, in words the user can act on."""


def colour_of(r: int, g: int, b: int) -> str:
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    if v < 0.2:
        return "black"
    if s < 0.18:
        return "white" if v > 0.85 else "grey"
    deg = h * 360
    if (deg < 15 or deg >= 345) and v < 0.55 and s > 0.35:
        return "brown" if deg < 15 else "red"
    if deg < 15 or deg >= 345:
        return "red"
    if deg < 40:
        return "brown" if v < 0.6 else "orange"
    if deg < 68:
        return "yellow" if v > 0.5 else "brown"
    if deg < 170:
        return "green"
    if deg < 255:
        return "blue"
    if deg < 290:
        return "purple"
    return "pink"


def colour_shares(img) -> dict[str, float]:
    """How much of a picture is each named colour."""
    small = img.convert("RGB").resize((32, 32))
    counts = Counter(colour_of(*px) for px in small.get_flattened_data())
    total = sum(counts.values()) or 1
    return {k: v / total for k, v in counts.items()}


def _group_in(snap: Snapshot, where: str) -> Group:
    """"in the toolbar", "in the list": the group a person would mean by that."""
    where = where.strip().lower()
    if where == "toolbar":
        bars = [g for g in snap.groups if g.kind == "row"
                and sum(1 for m in g.members if m.role in ("button", "menuitem", "tab")) * 2 >= len(g.members)]
        found = min(bars, key=lambda g: (g.members[0].box.top, g.members[0].box.left), default=None)
    elif where == "menu":
        found = max((g for g in snap.groups if any(m.role == "menuitem" for m in g.members)),
                    key=lambda g: len(g.members), default=None)
    elif where in ("list", "grid"):
        found = max((g for g in snap.groups if g.kind == where), key=lambda g: g.size, default=None)
    else:
        found = None
    if found is None:
        raise NoMatch(f"I can't see a {where} here.")
    return found


def _fits(g: Group, kind: str) -> bool:
    buttons = sum(1 for m in g.members if m.role in ("button", "menuitem", "tab"))
    return buttons * 2 >= len(g.members) if kind == "button" else buttons * 2 < len(g.members)


def _group(snap: Snapshot, sel: dict, last: Element | None) -> Group:
    if sel.get("in"):
        return _group_in(snap, str(sel["in"]))
    kind = str(sel.get("kind") or "").strip().lower()
    if kind in ("button", "item") and sel.get("group") is None:
        lg = snap.group(last.group) if last is not None and last.group else None
        if lg is not None and _fits(lg, kind):
            return lg
        fitting = [g for g in snap.groups if _fits(g, kind)]
        if fitting:
            return max(fitting, key=lambda g: g.size)
    gid = sel.get("group")
    if gid is not None:
        try:
            g = snap.group(int(gid))
        except (TypeError, ValueError):
            g = None
        if g is None:
            raise NoMatch(f"There's no group {gid} on screen. There {'is' if len(snap.groups) == 1 else 'are'} "
                          f"{len(snap.groups)}.")
        return g
    if last is not None and last.group and snap.group(last.group):
        return snap.group(last.group)
    g = snap.main_group()
    if g is None:
        raise NoMatch("I can't see a set of repeated items here.")
    return g


def _nth(seq: list, n: int, what: str) -> Any:
    if n == 0:
        raise NoMatch(f"Counting starts at 1 for {what}.")
    i = n - 1 if n > 0 else len(seq) + n
    if not 0 <= i < len(seq):
        if len(seq) == 1:
            what = what[:-1] if what.endswith("s") else what
            raise NoMatch(f"There's only 1 {what} I can see." if what != "of them" else "There's only one I can see.")
        raise NoMatch(f"There are only {len(seq)} {what} I can see.")
    return seq[i]


def _int(sel: dict, key: str) -> int | None:
    v = sel.get(key)
    if v is None:
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        raise NoMatch(f"'{key}' should be a number.")


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _relative(snap: Snapshot, base: Element, direction: str, steps: int) -> Element:
    g = snap.group_of(base)
    for _ in range(max(1, steps)):
        if g is not None:
            base = _step_in_group(g, base, direction)
        else:
            base = _step_anywhere(snap, base, direction)
    return base


def _step_in_group(g: Group, base: Element, direction: str) -> Element:
    if direction in ("before", "after"):
        i = base.index + (1 if direction == "after" else -1)
        if not 1 <= i <= len(g.members):
            raise NoMatch("That's the " + ("last" if direction == "after" else "first") + " one I can see.")
        return g.members[i - 1]
    if direction in ("left", "right"):
        row = g.row_members(base.row)
        c = base.col + (1 if direction == "right" else -1)
        if not 1 <= c <= len(row):
            raise NoMatch(f"There's nothing to the {direction} of it in that row.")
        return row[c - 1]
    r = base.row + (1 if direction == "below" else -1)
    row = g.row_members(r)
    if not row:
        raise NoMatch(f"There's no row {'below' if direction == 'below' else 'above'} it that I can see.")
    return max(row, key=lambda m: (overlap_x(m.box, base.box), -abs(m.box.left - base.box.left)))


def _step_anywhere(snap: Snapshot, base: Element, direction: str) -> Element:
    b = base.box
    cands = []
    for e in snap.elements:
        if e is base:
            continue
        r = e.box
        if direction in ("right", "after") and r.left >= b.right - 2 and overlap_y(r, b) > 0:
            cands.append((r.left - b.right, e))
        elif direction in ("left", "before") and r.right <= b.left + 2 and overlap_y(r, b) > 0:
            cands.append((b.left - r.right, e))
        elif direction == "below" and r.top >= b.bottom - 2 and overlap_x(r, b) > 0:
            cands.append((r.top - b.bottom, e))
        elif direction == "above" and r.bottom <= b.top + 2 and overlap_x(r, b) > 0:
            cands.append((b.top - r.bottom, e))
    if not cands:
        raise NoMatch(f"I can't see anything {direction} it.")
    return min(cands, key=lambda c: c[0])[1]


def resolve(snap: Snapshot, target: Any, last: Element | None = None,
            crop: Callable[[Rect], Any] | None = None) -> Element:
    """The element the selector means, or NoMatch with a reason."""
    if isinstance(target, str):
        target = {"id": target}
    if not isinstance(target, dict) or not target:
        raise NoMatch("needs a target: an id like e12, or a selector such as {\"row\": 2, \"col\": 3}")
    sel = {str(k).lower(): v for k, v in target.items()}

    if sel.get("id") is not None:
        ident = str(sel["id"]).strip().lower()
        if ident in ("last", "that", "it"):
            if last is None:
                raise NoMatch("I haven't picked anything yet.")
            return last
        el = snap.get(ident)
        if el is None:
            raise NoMatch(f"There's no {ident} in the current list. Look again (screen.elements).")
        return el

    if sel.get("from") is not None:
        src = str(sel["from"]).strip().lower()
        base = last if src in ("last", "that", "it") else snap.get(src)
        if base is None:
            raise NoMatch("I haven't picked anything yet." if src in ("last", "that", "it")
                          else f"There's no {src} in the current list.")
        direction = str(sel.get("dir") or "").strip().lower()
        if direction not in DIRS:
            raise NoMatch(f"'dir' should be one of {', '.join(DIRS)}.")
        return _relative(snap, base, direction, _int(sel, "steps") or 1)

    text = str(sel.get("text") or "").strip().lower()
    if text:
        if sel.get("group") is not None:
            scope = _group(snap, sel, last).members
        else:
            scope = [x for e in snap.elements for x in [e] + [p for p in e.parts if p.id]]
        scored = []
        for order, e in enumerate(scope):
            # a tile is matched on its own name; its buttons are matched separately
            names = e.texts() if e.group else [e.name]
            names = [t for t in names if t]
            if names:
                scored.append((max(fuzz.partial_ratio(text, t.lower()) for t in names), -order, e))
        scored = [s for s in scored if s[0] >= 80]
        if not scored:
            raise NoMatch(f"I can't see anything matching “{text}”.")
        return max(scored, key=lambda s: (s[0], s[1]))[2]

    g = _group(snap, sel, last)
    members = g.members

    row, col = _int(sel, "row"), _int(sel, "col")
    if row is not None or col is not None:
        if row is None:
            if g.rows == 1:
                row = 1
            else:
                raise NoMatch(f"Which row? There are {g.rows}.")
        rows = sorted({m.row for m in members})
        r = _nth(rows, row, "rows")
        line = g.row_members(r)
        if col is None:
            if len(line) == 1:
                return line[0]
            raise NoMatch(f"Which one in row {r}? There are {len(line)}.")
        return _nth(line, col, f"in row {r}" if len(line) != 1 else "in that row")

    index = _int(sel, "index")
    if index is not None:
        return _nth(members, index, "of them")

    pick = str(sel.get("pick") or "").strip().lower()
    if pick:
        if pick not in PICKS:
            raise NoMatch(f"'pick' should be one of {', '.join(PICKS)}.")
        if pick in ("cheapest", "dearest"):
            priced = [m for m in members if m.price is not None]
            if not priced:
                raise NoMatch("I can't see prices on these.")
            return (min if pick == "cheapest" else max)(priced, key=lambda m: (m.price, m.index))
        if pick == "best_rated":
            rated = [m for m in members if m.rating is not None]
            if not rated:
                raise NoMatch("I can't see ratings on these.")
            return max(rated, key=lambda m: (m.rating, m.reviews or 0, -m.index))
        counted = [m for m in members if m.reviews]
        if not counted:
            raise NoMatch("I can't see review counts on these.")
        return max(counted, key=lambda m: (m.reviews, -m.index))

    colour = str(sel.get("colour") or sel.get("color") or "").strip().lower()
    if colour:
        colour = SYNONYMS.get(colour, colour)
        if colour not in COLOURS:
            raise NoMatch(f"I can tell {', '.join(COLOURS[:-1])} and {COLOURS[-1]} apart, not “{colour}”.")
        if crop is None:
            raise NoMatch("I can't see colours here.")
        best, share = None, 0.0
        for m in members:
            pic = next((p for p in [m] + m.parts if p.role == "image"), m)
            try:
                s = colour_shares(crop(pic.box)).get(colour, 0.0)
            except Exception:
                continue
            if s > share:
                best, share = m, s
        if best is None or share < MIN_SHARE:
            raise NoMatch(f"None of them looks {colour} to me.")
        return best

    raise NoMatch("needs one of: id, row and col, index, from and dir, pick, colour or text")
