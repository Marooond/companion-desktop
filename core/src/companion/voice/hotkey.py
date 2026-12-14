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


MOD_ORDER = ((0x2, "Ctrl"), (0x1, "Alt"), (0x4, "Shift"), (0x8, "Win"))
KEY_NAMES = {0x20: "Space", 0x0D: "Enter", 0x09: "Tab", 0x1B: "Esc", 0xC0: "`", 0x2D: "Insert", 0x13: "Pause",
             0x91: "ScrollLock"}
KEY_NAMES.update({0x6F + i: f"F{i}" for i in range(1, 25)})
# keys that are fine on their own as a system-wide shortcut (nobody types them)
SOLO_OK = {0x13, 0x91} | {0x6F + i for i in range(13, 25)}


def canonical_combo(combo: str) -> str:
    """'shift+ctrl+k' -> 'Ctrl+Shift+K'. Refuses a plain key: a system-wide shortcut without
    Ctrl, Alt or Win would swallow that key everywhere."""
    mods, vk = parse_combo(combo)
    if not mods & 0xB and vk not in SOLO_OK:
        raise HotkeyError("A shortcut needs Ctrl, Alt or Win, or it would take that key from every app")
    name = KEY_NAMES.get(vk) or chr(vk)
    return "+".join([n for bit, n in MOD_ORDER if mods & bit] + [name])


def is_free(combo: str) -> bool:
    """Can we register this shortcut right now? (Tries it on a throwaway thread and lets it go.)"""
    mods, vk = parse_combo(combo)
    result: list[bool] = []

    def probe() -> None:
        ok = bool(user32.RegisterHotKey(None, 0xBFFF, mods | MOD_NOREPEAT, vk))
        if ok:
            user32.UnregisterHotKey(None, 0xBFFF)
        result.append(ok)
    t = threading.Thread(target=probe, name="hotkey-probe", daemon=True)
    t.start()
    t.join(2)
    return bool(result and result[0])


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

    def join(self, timeout: float = 2.0) -> None:
        """Wait until the shortcut is released, so it can be registered again straight away."""
        if self._thread.is_alive():
            self._thread.join(timeout)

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
