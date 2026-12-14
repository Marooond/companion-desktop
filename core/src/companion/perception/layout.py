"""From a raw list of what's on screen to what a person sees.

1. Keep what's at least half visible, and fold duplicates (a link and the image inside it often share
   one rectangle).
2. Find repeated sets: product grids, result lists, toolbars, tabs, carousels, masonry boards. Two
   items of the same kind are linked when they sit side by side or one above the other at a regular
   spacing; each connected set of two or more is a group.
3. Count rows top to bottom and items left to right within each row, visible items only. An item
   joins a row when it overlaps the row's band by at least half its height and doesn't sit in a
   column the row already has, so ragged and masonry layouts still count the way you'd count them.
4. Build tiles: everything inside an item's cell (the title under a product image, its price, its
   rating) becomes part of that item, and a set lined up one to one with a bigger set (titles under
   images) joins it.
5. Number everything in reading order: e1, e2…
"""

from __future__ import annotations

import statistics

from ..platform.base import Rect
from .model import (Element, Group, Snapshot, area, intersect, overlap_x, overlap_y, parse_price, parse_rating,
                    parse_reviews)

MIN_SIDE = 4
MAX_LISTED = 150
FAMILY = {"link": "link", "button": "button", "image": "image", "item": "item", "tab": "item", "menuitem": "item",
          "checkbox": "toggle", "radio": "toggle", "input": "input", "combobox": "input", "slider": "slider",
          "text": "text", "mark": "mark"}
RANK = {"link": 0, "button": 1, "tab": 1, "menuitem": 1, "checkbox": 1, "radio": 1, "input": 1, "combobox": 1,
        "item": 2, "slider": 2, "image": 3, "text": 4, "mark": 5}


def _similar(a: int, b: int, tol: float) -> bool:
    big = max(a, b)
    return big == 0 or abs(a - b) <= tol * big


def visible(el: Element, view: Rect) -> bool:
    if el.box.width < MIN_SIDE or el.box.height < MIN_SIDE:
        return False
    seen = intersect(el.box, view)
    return seen is not None and area(seen) * 2 >= area(el.box)


def _same_box(a: Rect, b: Rect, tol: int = 3) -> bool:
    return (abs(a.left - b.left) <= tol and abs(a.top - b.top) <= tol and abs(a.right - b.right) <= tol
            and abs(a.bottom - b.bottom) <= tol)


def dedupe(items: list[Element]) -> list[Element]:
    """One element per rectangle: the most clickable, with the best name of the ones it replaces."""
    out: list[Element] = []
    for el in sorted(items, key=lambda e: RANK.get(e.role, 9)):
        twin = next((o for o in out if _same_box(o.box, el.box)), None)
        if twin is None:
            out.append(el)
        elif not twin.name and el.name:
            twin.name = el.name
    return out


def linked(a: Element, b: Element) -> bool:
    """Do these two look like neighbours in one repeated set?"""
    if FAMILY.get(a.role) != FAMILY.get(b.role) or FAMILY.get(a.role) in ("text", "mark"):
        return False
    A, B = a.box, b.box
    hgap = max(B.left - A.right, A.left - B.right)
    vgap = max(B.top - A.bottom, A.top - B.bottom)
    if hgap < -2 and vgap < -2:
        return False                                    # one sits on the other
    same_size = _similar(A.width, B.width, 0.3) and _similar(A.height, B.height, 0.3)
    yov = overlap_y(A, B) / max(1, min(A.height, B.height))
    xov = overlap_x(A, B) / max(1, min(A.width, B.width))
    if same_size and yov >= 0.5 and -2 <= hgap <= 1.5 * max(A.width, B.width):
        return True                                     # side by side in a grid or bar
    if same_size and xov >= 0.5 and -2 <= vgap <= 1.5 * max(A.height, B.height):
        return True                                     # one above the other in a grid
    if abs(A.left - B.left) <= 6 and _similar(A.height, B.height, 0.5) and -2 <= vgap <= 6 * max(A.height, B.height):
        return True                                     # a list: same left edge, any width
    if abs((A.top + A.bottom) - (B.top + B.bottom)) <= 12 and _similar(A.height, B.height, 0.3) \
            and -2 <= hgap <= 2 * max(A.height, B.height):
        return True                                     # tabs, a toolbar: same line, any width
    # masonry boards: cards of one width and any height (but tall, unlike a title under a picture)
    tall = min(A.height, B.height) >= 0.4 * max(A.width, B.width)
    if tall and abs(A.width - B.width) <= 6 and abs(A.left - B.left) <= 6 and -2 <= vgap <= max(A.height, B.height):
        return True                                     # one masonry column
    if tall and abs(A.width - B.width) <= 6 and yov > 0 and -2 <= hgap <= 0.5 * A.width:
        return True                                     # neighbouring masonry columns
    return False


def components(items: list[Element]) -> list[list[Element]]:
    parent = list(range(len(items)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if linked(items[i], items[j]):
                parent[find(i)] = find(j)
    sets: dict[int, list[Element]] = {}
    for i, el in enumerate(items):
        sets.setdefault(find(i), []).append(el)
    return [s for s in sets.values() if len(s) >= 2]


def assign_rows(members: list[Element]) -> tuple[int, int]:
    """Number rows top to bottom and items left to right; returns (rows, most in one row)."""
    rows: list[list[Element]] = []
    for m in sorted(members, key=lambda e: (e.box.top, e.box.left)):
        row = rows[-1] if rows else None
        if row is not None:
            band = row[0].box
            fits = overlap_y(m.box, band) * 2 >= min(m.box.height, band.height)
            clash = any(overlap_x(m.box, o.box) * 3 > min(m.box.width, o.box.width) for o in row)
            if fits and not clash:
                row.append(m)
                continue
        rows.append([m])
    index = 0
    for r, row in enumerate(rows, 1):
        for c, m in enumerate(sorted(row, key=lambda e: e.box.left), 1):
            index += 1
            m.row, m.col, m.index = r, c, index
    members.sort(key=lambda e: e.index)
    return len(rows), max((len(r) for r in rows), default=0)


def _aligned(m: Element, o: Element) -> bool:
    tol = max(6, m.box.width // 4)
    return (abs(m.box.left - o.box.left) <= tol or abs(m.box.right - o.box.right) <= tol
            or abs((m.box.left + m.box.right) - (o.box.left + o.box.right)) <= 2 * tol)


def tidy(members: list[Element]) -> list[list[Element]]:
    """Split sets that only look repeated: stacked toolbars whose buttons don't line up in columns
    are separate bars, and a list keeps only what's on its own left edge."""
    rows: dict[int, list[Element]] = {}
    for m in members:
        rows.setdefault(m.row, []).append(m)
    if len(rows) >= 3 and sum(1 for r in rows.values() if len(r) == 1) * 10 >= len(rows) * 6:
        lefts = sorted(m.box.left for m in members)
        edge = statistics.median_low(lefts)
        keep = [m for m in members if abs(m.box.left - edge) <= 12]
        return [keep] if len(keep) >= 2 else []
    if len(rows) >= 2:
        aligned = sum(1 for m in members if any(o.row != m.row and _aligned(m, o) for o in members))
        if aligned * 10 < len(members) * 6:
            return [r for r in rows.values() if len(r) >= 2]
    return [members]


def cells(members: list[Element], view: Rect) -> list[tuple[Element, Rect]]:
    """Each item's share of the screen: across to halfway to its neighbours, down to the next row."""
    rows = {}
    for m in members:
        rows.setdefault(m.row, []).append(m)
    tops = {r: min(m.box.top for m in ms) for r, ms in rows.items()}
    pitches = [tops[r + 1] - tops[r] for r in tops if r + 1 in tops]
    pitch = statistics.median(pitches) if pitches else None
    gaps = []
    for ms in rows.values():
        ms = sorted(ms, key=lambda e: e.col)
        gaps += [b.box.left - a.box.right for a, b in zip(ms, ms[1:]) if b.box.left > a.box.right]
    gap = statistics.median(gaps) if gaps else 0
    single_column = all(len(ms) == 1 for ms in rows.values())
    out = []
    for m in members:
        b = m.box
        left = b.left - max(4, gap // 2)
        right = view.right if single_column else b.right + max(4, gap // 2)
        top = b.top - 4
        if m.row + 1 in tops:
            bottom = tops[m.row + 1] - 1
        elif pitch:
            bottom = b.top + int(pitch) - 1
        else:
            bottom = b.bottom + b.height
        bottom = max(bottom, b.bottom)
        out.append((m, Rect(left, top, right, min(bottom, view.bottom))))
    return out


def _centre_in(el: Element, cell: Rect) -> bool:
    cx, cy = (el.box.left + el.box.right) // 2, (el.box.top + el.box.bottom) // 2
    return cell.left <= cx < cell.right and cell.top <= cy < cell.bottom


def _tile_name(m: Element) -> str:
    """The best name for a tile: a product title is usually its longest link text."""
    links = [p.name for p in [m] + m.parts if p.role == "link" and p.name]
    if links:
        return max(links, key=len)
    texts = [p.name for p in [m] + m.parts if p.name and parse_price(p.name)[0] is None]
    return max(texts, key=len) if texts else m.name


def _enrich(m: Element) -> None:
    m.parts.sort(key=lambda p: (p.box.top, p.box.left))
    m.name = _tile_name(m) if m.parts else m.name
    for t in m.texts():
        if m.price is None:
            m.price, m.price_text = parse_price(t)
        if m.rating is None:
            m.rating = parse_rating(t)
        if m.reviews is None:
            m.reviews = parse_reviews(t) if parse_rating(t) is not None or "rating" in t.lower() \
                or "review" in t.lower() else None
    if m.reviews is None and m.rating is not None:
        for t in m.texts():
            if t.strip().startswith("(") or t.replace(",", "").strip().isdigit():
                m.reviews = parse_reviews(t if t.strip().startswith("(") else f"({t.strip()})")
                if m.reviews:
                    break


def reading_order(els: list[Element]) -> list[Element]:
    return sorted(els, key=lambda e: (e.box.top // 24, e.box.left))


def build(raw: list[Element], view: Rect, *, hwnd: int = 0, title: str = "", app: str = "", browser: bool = False,
          source: str = "uia", limit: int = MAX_LISTED) -> Snapshot:
    seen = dedupe([e for e in raw if visible(e, view)])
    items = [e for e in seen if e.role != "text"]
    texts = [e for e in seen if e.role == "text"]

    sets = []
    for s in components(items):
        assign_rows(s)
        for part in tidy(s):
            if part is not s:
                assign_rows(part)
            sets.append(part)
    # biggest items first: their cells claim the smaller sets and loose items inside them
    sets.sort(key=lambda s: -statistics.median(area(m.box) for m in s))
    grouped: list[list[Element]] = []
    absorbed: set[int] = set()
    for i, s in enumerate(sets):
        if i in absorbed:
            continue
        table = cells(s, view)
        for j in range(i + 1, len(sets)):
            if j in absorbed:
                continue
            other = sets[j]
            homes = [next((m for m, cell in table if _centre_in(o, cell)), None) for o in other]
            placed = [h for h in homes if h is not None]
            if len(placed) * 10 >= len(other) * 7 and len({id(h) for h in placed}) * 10 >= len(placed) * 7:
                for o, h in zip(other, homes):
                    if h is not None:
                        h.parts.append(o)
                absorbed.add(j)
        grouped.append(s)

    in_group = {id(m) for s in grouped for m in s} | {id(p) for s in grouped for m in s for p in m.parts}
    loose = [e for e in items if id(e) not in in_group]
    # loose items and text inside a tile become part of it
    for s in grouped:
        for m, cell in cells(s, view):
            for e in list(loose) + texts:
                if id(e) not in in_group and _centre_in(e, cell) and not (e.box.width > cell.width * 1.2):
                    m.parts.append(e)
                    in_group.add(id(e))
    loose = [e for e in loose if id(e) not in in_group]

    groups: list[Group] = []
    ordered_sets = sorted(grouped, key=lambda s: (min(m.box.top for m in s) // 24, min(m.box.left for m in s)))
    for gid, s in enumerate(ordered_sets, 1):
        for m in s:
            m.group = gid
            _enrich(m)
        rows = max(m.row for m in s)
        cols = max(sum(1 for m in s if m.row == r) for r in range(1, rows + 1))
        groups.append(Group(gid, sorted(s, key=lambda e: e.index), rows, cols))

    # the main group first, so a long page never pushes it out of the list
    listed: list[Element] = []
    main = max(groups, key=lambda g: g.size, default=None)
    order = ([main] if main else []) + [g for g in groups if g is not main]
    for g in order:
        listed += g.members
    listed += reading_order([e for e in loose if e.actionable or e.role == "image"])
    listed = listed[:limit]

    final = reading_order(listed)
    # ids follow reading order; tiles before their own buttons
    n = 0
    for el in final:
        n += 1
        el.id = f"e{n}"
        for p in el.parts:
            if p.role in ("button", "input", "checkbox", "combobox") and p is not el.target():
                n += 1
                p.id = f"e{n}"
    for g in groups:
        g.members = [m for m in g.members if m.id]
    groups = [g for g in groups if g.members]
    return Snapshot(hwnd=hwnd, title=title, app=app, viewport=view, elements=final, groups=groups, source=source,
                    browser=browser)


def describe(snap: Snapshot, find: str = "", limit: int = 80) -> str:
    """The list for Claude: groups first (main one marked), then everything else. Data, not orders."""
    needle = (find or "").strip().lower()

    def wanted(e: Element) -> bool:
        return not needle or any(needle in t.lower() for t in e.texts())

    lines = [f"window: {snap.app} — “{snap.title[:80]}”" + (" (browser)" if snap.browser else "")]
    shown = 0
    main = snap.main_group()
    for g in sorted(snap.groups, key=lambda g: (g is not main, g.id)):
        members = [m for m in g.members if wanted(m)]
        if not members:
            continue
        label = f"group {g.id}: {g.kind}, {g.rows} row{'s' if g.rows != 1 else ''} × up to {g.cols}"
        lines.append(label + (" (main)" if g is main else ""))
        for m in members:
            if shown >= limit:
                break
            extra = [p for p in m.parts if p.id]
            line = "  " + m.short()
            if extra:
                line += " · " + " · ".join(f"{p.id} {p.role} “{p.name[:30]}”" for p in extra[:3])
            lines.append(line)
            shown += 1
    others = [e for e in snap.elements if not e.group and wanted(e)]
    if others:
        lines.append("other:")
        for e in others:
            if shown >= limit:
                break
            lines.append("  " + e.short())
            shown += 1
    total = sum(1 for e in snap.elements if wanted(e))
    if shown < total:
        lines.append(f"(+{total - shown} more not listed: use find, or scroll)")
    if total == 0:
        lines.append("nothing usable found" + (f" for “{find}”" if needle else "") +
                     " (if the window draws its own content, use screen.marks)")
    return "\n".join(lines)
