"""Draw the app icon (shell/src-tauri/icons/icon.ico and icon.png).

The icon is the orb as the overlay draws it: a dark glass bead with a faint rim, holding a sphere
of glowing points. Each size is drawn on its own (supersampled, then reduced) with a dot count
that suits it, so the 16 px tray icon is a few clear points, not a blur.

    uv run python tools/make_icon.py
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
ICONS = ROOT / "shell" / "src-tauri" / "icons"
ACCENT = (56, 225, 255)
SS = 8  # supersampling factor

# icon size -> number of points on the sphere
DOTS = {16: 9, 20: 12, 24: 15, 32: 24, 40: 34, 48: 46, 64: 80, 128: 210, 256: 420}


def sphere(n: int) -> list[tuple[float, float, float]]:
    """Evenly spread points on a unit sphere (Fibonacci lattice), turned for a pleasing view."""
    pts = []
    yaw, pitch = 0.6, 0.35
    cy, sy, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    for i in range(n):
        y = 1 - 2 * (i + 0.5) / n
        r = math.sqrt(1 - y * y)
        th = i * 2.39996
        x, z = math.cos(th) * r, math.sin(th) * r
        x1, z1 = x * cy + z * sy, -x * sy + z * cy
        y1, z2 = y * cp - z1 * sp, y * sp + z1 * cp
        pts.append((x1, y1, z2))
    return pts


def mix(a: tuple[int, int, int], b: tuple[int, int, int], f: float) -> tuple[int, int, int]:
    return tuple(round(a[k] + (b[k] - a[k]) * f) for k in range(3))  # type: ignore[return-value]


def draw(size: int) -> Image.Image:
    S = size * SS
    c = S / 2
    bead = S * 0.47
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    # the bead: dark glass, slightly lighter towards the top
    base = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    bd = ImageDraw.Draw(base)
    steps = 24
    for k in range(steps):
        f = k / steps
        rr = bead * (1 - f * 0.9)
        col = mix((7, 10, 17), (20, 30, 46), f)
        oy = -bead * 0.18 * f
        bd.ellipse((c - rr, c - rr + oy, c + rr, c + rr + oy), fill=col + (255,))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).ellipse((c - bead, c - bead, c + bead, c + bead), fill=255)
    img.paste(base, (0, 0), mask)

    # soft accent glow inside the bead
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse((c - bead * 0.62, c - bead * 0.62, c + bead * 0.62, c + bead * 0.62),
                                 fill=ACCENT + (60,))
    glow = glow.filter(ImageFilter.GaussianBlur(bead * 0.28))
    img.alpha_composite(Image.composite(glow, Image.new("RGBA", (S, S), (0, 0, 0, 0)), mask))

    # the points: back ones small and dim, front ones larger and white-hot
    n = DOTS.get(size, max(9, round(size * 1.6)))
    pts = sorted(sphere(n), key=lambda p: p[2], reverse=True)   # far (positive z) first
    radius = bead * 0.74
    core_px = max(1.15, min(2.6, 0.9 + size / 40)) * SS          # dot diameter at the front
    halo = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    dots = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    hd, dd = ImageDraw.Draw(halo), ImageDraw.Draw(dots)
    for x, y, z in pts:
        f = 2.6 / (2.6 + z)
        near = max(0.0, min(1.0, 0.5 - z * 0.5))
        px, py = c + x * f * radius, c - y * f * radius
        d = core_px * (0.55 + 0.6 * near) * f
        a = round(255 * (0.25 + 0.75 * near))
        col = mix(ACCENT, (255, 255, 255), 0.55 * near * near)
        hd.ellipse((px - d * 1.6, py - d * 1.6, px + d * 1.6, py + d * 1.6), fill=ACCENT + (round(a * 0.35),))
        dd.ellipse((px - d / 2, py - d / 2, px + d / 2, py + d / 2), fill=col + (a,))
    img.alpha_composite(halo.filter(ImageFilter.GaussianBlur(core_px * 0.9)))
    img.alpha_composite(dots)

    # faint rim
    ImageDraw.Draw(img).ellipse((c - bead * 0.985, c - bead * 0.985, c + bead * 0.985, c + bead * 0.985),
                                outline=ACCENT + (70,), width=max(1, round(S / 128)))
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    frames = {s: draw(s) for s in sizes}
    big = frames[256]
    big.save(ICONS / "icon.png")
    big.save(ICONS / "icon.ico", sizes=[(s, s) for s in sizes],
             append_images=[frames[s] for s in sizes if s != 256])
    print("wrote", ICONS / "icon.ico", "and icon.png")


if __name__ == "__main__":
    main()
