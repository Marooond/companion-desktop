"""The vision fallback (set-of-marks): a screenshot with numbered boxes, so Claude answers with a
number instead of guessing pixels. Used only when the element list can't answer (canvas, games,
apps that expose nothing). With no candidates at all, the boxes are a numbered grid; a second call
zooms into one cell with a finer grid."""

from __future__ import annotations

import io
from dataclasses import dataclass

from ..platform.base import Rect

MAX_MARKS = 60
GRID = (8, 6)          # columns, rows over a window or screen
ZOOM_GRID = (4, 4)
MAX_SIDE = 1568        # the longest side of the picture Claude gets (as screen.look)
COLOURS = ((255, 214, 10), (56, 225, 255), (255, 92, 92), (69, 242, 154), (164, 124, 255))


@dataclass
class View:
    """Where a picture came from: map a point in the picture back to the screen."""
    region: Rect
    scale: float           # picture pixels per screen pixel

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        return (int(round(self.region.left + x / self.scale)), int(round(self.region.top + y / self.scale)))


def grid(region: Rect, cols: int, rows: int) -> list[Rect]:
    out = []
    for r in range(rows):
        for c in range(cols):
            left = region.left + region.width * c // cols
            right = region.left + region.width * (c + 1) // cols
            top = region.top + region.height * r // rows
            bottom = region.top + region.height * (r + 1) // rows
            out.append(Rect(left, top, right, bottom))
    return out


def scale_for(region: Rect, max_side: int = MAX_SIDE, upscale: bool = False) -> float:
    side = max(region.width, region.height, 1)
    s = max_side / side
    return s if upscale else min(1.0, s)


def draw(image, region: Rect, marks: list[tuple[str, Rect]], scale: float) -> bytes:
    """`image` is a PIL image of `region` at screen resolution. Returns a JPEG with numbered boxes."""
    from PIL import Image, ImageDraw, ImageFont
    w, h = max(1, int(region.width * scale)), max(1, int(region.height * scale))
    pic = image.convert("RGB").resize((w, h), Image.LANCZOS if scale < 1 else Image.BICUBIC)
    d = ImageDraw.Draw(pic, "RGBA")
    size = max(12, min(22, int(min(w, h) / 40)))
    try:
        font = ImageFont.load_default(size=size)
    except TypeError:                                   # older Pillow
        font = ImageFont.load_default()
    for i, (label, r) in enumerate(marks):
        colour = COLOURS[i % len(COLOURS)]
        box = ((r.left - region.left) * scale, (r.top - region.top) * scale,
               (r.right - region.left) * scale - 1, (r.bottom - region.top) * scale - 1)
        d.rectangle(box, outline=colour + (230,), width=2)
        text = label.lstrip("m")
        tw, th = d.textbbox((0, 0), text, font=font)[2:]
        tx, ty = box[0] + 2, box[1] + 2
        d.rectangle((tx - 2, ty - 1, tx + tw + 3, ty + th + 3), fill=(0, 0, 0, 200))
        d.text((tx, ty), text, fill=colour + (255,), font=font)
    buf = io.BytesIO()
    pic.save(buf, "JPEG", quality=80)
    return buf.getvalue()
