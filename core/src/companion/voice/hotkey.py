"""System-wide push-to-talk hotkey (RegisterHotKey) on its own message-loop thread."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
from typing import Callable

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

MODS = {"ctrl": 0x2, "control": 0x2, "alt": 0x1, "shift": 0x4, "win": 0x8}
MOD_NOREPEAT = 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
NAMED = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "backquote": 0xC0,
         "`": 0xC0, "insert": 0x2D, "pause": 0x13, "scrolllock": 0x91}
NAMED.update({f"f{i}": 0x6F + i for i in range(1, 25)})


class HotkeyError(RuntimeError):
    pass


def parse_combo(combo: str) -> tuple[int, int]:
    """'Ctrl+Space' -> (modifiers, virtual key)."""
    mods, vk = 0, None
    for part in [p.strip().lower() for p in combo.replace("-", "+").split("+") if p.strip()]:
        if part in MODS:
            mods |= MODS[part]
        elif part in NAMED:
            vk = NAMED[part]
        elif len(part) == 1 and part.isalnum():
            vk = ord(part.upper())
        else:
            raise HotkeyError(f"I don't recognise the key '{part}' in '{combo}'.")
    if vk is None:
        raise HotkeyError(f"'{combo}' has no main key.")
    return mods, vk


class GlobalHotkey:
    _next_id = 0xB000

    def __init__(self, combo: str, callback: Callable[[], None]):
        self.combo = combo
        self.callback = callback
        self.mods, self.vk = parse_combo(combo)
        GlobalHotkey._next_id += 1
        self._id = GlobalHotkey._next_id
        self._thread_id = 0
        self._ready = threading.Event()
        self.error: str | None = None
        self._thread = threading.Thread(target=self._run, name="hotkey", daemon=True)

    def start(self) -> None:
        self._thread.start()
        self._ready.wait(2)
        if self.error:
            raise HotkeyError(self.error)

    def stop(self) -> None:
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)

    def _run(self) -> None:
        self._thread_id = kernel32.GetCurrentThreadId()
        if not user32.RegisterHotKey(None, self._id, self.mods | MOD_NOREPEAT, self.vk):
            self.error = f"{self.combo} is already used by another app. Pick a different shortcut in settings."
            self._ready.set()
            return
        self._ready.set()
        msg = wt.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == self._id:
                    try:
                        self.callback()
                    except Exception:
                        pass
        finally:
            user32.UnregisterHotKey(None, self._id)
