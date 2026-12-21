"""Radios, brightness, screenshots, clipboard, Recycle Bin and notifications."""

from __future__ import annotations

import asyncio
import io
import os
import time
from pathlib import Path

from ...appinfo import APP_NAME
from ..base import Rect

_RADIO_KIND = {"wifi": "WI_FI", "bluetooth": "BLUETOOTH"}


async def _radio(kind: str):
    from winrt.windows.devices.radios import Radio, RadioKind
    want = getattr(RadioKind, _RADIO_KIND[kind])
    for r in await Radio.get_radios_async():
        if r.kind == want:
            return r
    return None


def get_radio(kind: str) -> bool | None:
    async def go():
        r = await _radio(kind)
        if r is None:
            return None
        return r.state.name.upper() == "ON"
    try:
        return asyncio.run(go())
    except Exception:
        return None


def set_radio(kind: str, on: bool) -> bool:
    async def go():
        from winrt.windows.devices.radios import Radio, RadioState
        await Radio.request_access_async()
        r = await _radio(kind)
        if r is None:
            return False
        await r.set_state_async(RadioState.ON if on else RadioState.OFF)
        for _ in range(20):
            r = await _radio(kind)
            if r and (r.state.name.upper() == "ON") == on:
                return True
            await asyncio.sleep(0.1)
        return False
    try:
        return asyncio.run(go())
    except Exception:
        return False


# ------------------------------------------------------------------------ brightness
def get_brightness() -> list[int]:
    import screen_brightness_control as sbc
    try:
        return [int(b) for b in sbc.get_brightness()]
    except Exception:
        return []


def set_brightness(levels: list[int]) -> None:
    import screen_brightness_control as sbc
    for i, level in enumerate(levels):
        try:
            sbc.set_brightness(level, display=i)
        except Exception:
            pass


# ------------------------------------------------------------------------ screenshots
FOLDERID_SCREENSHOTS = "b7bede81-df94-4682-a7d8-57a52620b86f"


def screenshots_dir(configured: str | None) -> Path:
    if configured:
        d = Path(os.path.expandvars(configured))
    else:
        from .apps import _known_folder
        found = _known_folder(FOLDERID_SCREENSHOTS)
        d = Path(found) if found else Path.home() / "Pictures" / "Screenshots"
    d.mkdir(parents=True, exist_ok=True)
    return d


def capture(rect: Rect, folder: Path) -> Path:
    import mss
    import mss.tools
    path = folder / f"{APP_NAME} {time.strftime('%Y-%m-%d %H-%M-%S')}.png"
    with mss.mss() as s:
        shot = s.grab({"left": rect.left, "top": rect.top, "width": rect.width, "height": rect.height})
        mss.tools.to_png(shot.rgb, shot.size, output=str(path))
    return path


def grab(rect: Rect):
    """A picture of part of the screen at full resolution, as a PIL image: in memory only."""
    import mss
    from PIL import Image
    with mss.mss() as s:
        shot = s.grab({"left": rect.left, "top": rect.top, "width": max(1, rect.width), "height": max(1, rect.height)})
    return Image.frombytes("RGB", shot.size, shot.rgb)


def capture_jpeg(rect: Rect, max_side: int = 1568, quality: int = 80) -> bytes:
    """A picture of the screen for Claude to look at: in memory only, never saved, scaled so the
    long side is at most max_side (bigger costs more tokens and isn't read any better)."""
    import mss
    from PIL import Image
    with mss.mss() as s:
        shot = s.grab({"left": rect.left, "top": rect.top, "width": rect.width, "height": rect.height})
    img = Image.frombytes("RGB", shot.size, shot.rgb)
    img.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def copy_text(text: str) -> bool:
    """Put text on the clipboard (the card's Copy button)."""
    import win32clipboard
    for _ in range(5):                       # another app may have it open for a moment
        try:
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardText(text, win32clipboard.CF_UNICODETEXT)
                return True
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            time.sleep(0.05)
    return False


def clipboard_text(limit: int = 2000) -> str:
    """The clipboard's text, if it holds text. Read-only, and only the first `limit` characters."""
    import win32clipboard
    for _ in range(3):
        try:
            win32clipboard.OpenClipboard()
            try:
                if not win32clipboard.IsClipboardFormatAvailable(win32clipboard.CF_UNICODETEXT):
                    return ""
                return str(win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT))[:limit]
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            time.sleep(0.05)       # another app has it open: try again shortly
    return ""


def copy_image(path: Path) -> bool:
    import win32clipboard
    from PIL import Image
    buf = io.BytesIO()
    Image.open(path).convert("RGB").save(buf, "BMP")
    data = buf.getvalue()[14:]  # strip the BMP file header -> DIB
    for _ in range(5):
        try:
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32clipboard.CF_DIB, data)
            finally:
                win32clipboard.CloseClipboard()
            return True
        except Exception:
            time.sleep(0.1)
    return False


def recycle(path: Path) -> bool:
    """Move to the Recycle Bin (never a permanent delete)."""
    from win32com.shell import shell, shellcon
    flags = shellcon.FOF_ALLOWUNDO | shellcon.FOF_NOCONFIRMATION | shellcon.FOF_SILENT | shellcon.FOF_NOERRORUI
    try:
        result, aborted = shell.SHFileOperation((0, shellcon.FO_DELETE, str(path), None, flags, None, None))
        return result == 0 and not aborted and not path.exists()
    except Exception:
        return False


# ------------------------------------------------------------------------ notifications
def notify(title: str, body: str) -> None:
    try:
        from windows_toasts import Toast, WindowsToaster
        WindowsToaster(APP_NAME).show_toast(Toast([title, body]))
    except Exception:
        pass
