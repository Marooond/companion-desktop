"""What's on screen, as data: elements with their screen rectangles (physical pixels), the repeated
groups they form, and a snapshot of one window at one moment."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any

from ..platform.base import Rect

# roles, whatever the source (UI Automation or the page itself)
ROLES = ("link", "button", "image", "item", "tab", "menuitem", "checkbox", "radio", "input", "combobox", "slider",
         "text", "mark")
ACTIONABLE = ("link", "button", "item", "tab", "menuitem", "checkbox", "radio", "input", "combobox", "slider", "mark")

CURRENCY = r"(?:£|\$|€|¥|₹|GBP|USD|EUR|US\$|A\$|C\$)"
NUMBER = r"\d{1,3}(?:[,.\s\u00a0]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?"
PRICE = re.compile(rf"(?<![\w.,]){CURRENCY}\s?({NUMBER})|(?<![\w.,])({NUMBER})\s?{CURRENCY}(?!\w)", re.I)
RATING = re.compile(r"(\d(?:[.,]\d)?)\s*(?:out of\s*5|/\s*5\b|stars?\b)|★\s*(\d(?:[.,]\d)?)", re.I)
REVIEWS = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+)\s*(?:ratings?|reviews?|global ratings)\b|\((\d{1,3}(?:,\d{3})+|\d+)\)",
                     re.I)


def parse_price(text: str) -> tuple[float | None, str]:
    """The first price in `text`, as a number and as written ("£1,299.99" -> 1299.99)."""
    m = PRICE.search(text or "")
    if not m:
        return None, ""
    raw = (m.group(1) or m.group(2) or "").replace(" ", "").replace("\u00a0", "")
    tail = re.search(r"[.,](\d{1,2})$", raw)
    whole = re.sub(r"[.,]", "", raw[:tail.start()] if tail else raw)
    digits = f"{whole}.{tail.group(1)}" if tail else whole
    try:
        return float(digits), m.group(0).strip()
    except ValueError:
        return None, ""


def parse_rating(text: str) -> float | None:
    m = RATING.search(text or "")
    if not m:
        return None
    value = float((m.group(1) or m.group(2)).replace(",", "."))
    return value if 0 <= value <= 5 else None


def parse_reviews(text: str) -> int | None:
    m = REVIEWS.search(text or "")
    if not m:
        return None
    return int((m.group(1) or m.group(2)).replace(",", ""))


def area(r: Rect) -> int:
    return max(0, r.width) * max(0, r.height)


def overlap_x(a: Rect, b: Rect) -> int:
    return max(0, min(a.right, b.right) - max(a.left, b.left))


def overlap_y(a: Rect, b: Rect) -> int:
    return max(0, min(a.bottom, b.bottom) - max(a.top, b.top))


def intersect(a: Rect, b: Rect) -> Rect | None:
    r = Rect(max(a.left, b.left), max(a.top, b.top), min(a.right, b.right), min(a.bottom, b.bottom))
    return r if r.width > 0 and r.height > 0 else None


@dataclass(eq=False)
class Element:
    role: str
    name: str
    box: Rect
    value: str = ""                  # an input's text or a link's address
    ref: Any = None                  # the platform's handle, to check it's still there before acting
    id: str = ""                     # e1, e2… in this snapshot (m1… for marks)
    group: int = 0                   # 0: not part of a repeated set
    row: int = 0
    col: int = 0
    index: int = 0                   # position in its group, in reading order (1-based)
    parts: list["Element"] = field(default_factory=list)   # what sits inside its tile (title, price…)
    price: float | None = None
    price_text: str = ""
    rating: float | None = None
    reviews: int | None = None

    @property
    def actionable(self) -> bool:
        return self.role in ACTIONABLE

    def texts(self) -> list[str]:
        return [t for t in [self.name] + [p.name for p in self.parts] if t]

    def target(self) -> "Element":
        """What to click for this item: itself if it's clickable, else its first link (which opens it),
        else its first button. A tile's buttons are actions on it ("Add to basket"), not the item."""
        if self.role in ("link", "button", "tab", "menuitem", "checkbox", "radio", "input", "combobox", "mark"):
            return self
        for role in ("link", "button"):
            for p in self.parts:
                if p.role == role:
                    return p
        return self

    def short(self) -> str:
        name = self.name if len(self.name) <= 90 else self.name[:87].rstrip() + "…"
        bits = [f"{self.id}"]
        if self.group:
            bits.append(f"r{self.row}c{self.col}")
        bits.append(self.role)
        if name:
            bits.append(f"“{name}”")
        if self.price_text:
            bits.append(self.price_text)
        if self.rating is not None:
            bits.append(f"★{self.rating:g}" + (f" ({self.reviews:,})" if self.reviews else ""))
        elif self.value and self.role == "input":
            bits.append(f"= “{self.value[:40]}”")
        return " ".join(bits)


@dataclass
class Group:
    id: int
    members: list[Element]
    rows: int
    cols: int                        # the most items in one row

    @property
    def kind(self) -> str:
        if self.rows == 1:
            return "row"
        if self.cols == 1:
            return "list"
        return "grid"

    @property
    def size(self) -> int:
        return sum(area(m.box) for m in self.members)

    def at(self, row: int, col: int) -> Element | None:
        for m in self.members:
            if m.row == row and m.col == col:
                return m
        return None

    def row_members(self, row: int) -> list[Element]:
        return sorted((m for m in self.members if m.row == row), key=lambda m: m.col)


@dataclass
class Snapshot:
    hwnd: int
    title: str
    app: str
    viewport: Rect
    elements: list[Element]          # everything listed, in id order (group members are tiles)
    groups: list[Group]
    source: str = "uia"
    browser: bool = False
    taken: float = field(default_factory=time.monotonic)

    def get(self, ident: str) -> Element | None:
        ident = (ident or "").strip().lower()
        for e in self.elements:
            if e.id == ident:
                return e
            for p in e.parts:
                if p.id == ident:
                    return p
        return None

    def group(self, gid: int) -> Group | None:
        return next((g for g in self.groups if g.id == gid), None)

    def main_group(self) -> Group | None:
        return max(self.groups, key=lambda g: g.size, default=None)

    def group_of(self, el: Element) -> Group | None:
        return self.group(el.group) if el.group else None

    def age(self) -> float:
        return time.monotonic() - self.taken
