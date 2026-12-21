"""Installed-app index (Start menu), launching apps and matching windows to apps."""

from __future__ import annotations

import ctypes
import glob
import json
import os
import re
import subprocess
import time
import uuid
import winreg

from ... import timing
from ...router.catalog import AppEntry
from ..base import WindowInfo
from . import win32

JUNK = re.compile(
    r"\b(uninstall|uninstaller|readme|read me|help|documentation|release notes|website|license|"
    r"changelog|manual|support|faq|what's new|getting started|sample|samples)\b", re.I)

START_MENU_DIRS = [
    os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs"),
    os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs"),
]

BROWSER_EXES = {
    "chromehtml": "chrome.exe", "msedgehtm": "msedge.exe", "firefoxurl": "firefox.exe",
    "bravehtml": "brave.exe", "operastable": "opera.exe", "vivaldihtm": "vivaldi.exe",
}


def _known_folder(guid: str) -> str | None:
    class GUID(ctypes.Structure):
        _fields_ = [("d1", ctypes.c_ulong), ("d2", ctypes.c_ushort), ("d3", ctypes.c_ushort), ("d4", ctypes.c_ubyte * 8)]
    u = uuid.UUID(guid)
    g = GUID(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))
    out = ctypes.c_wchar_p()
    if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) != 0:
        return None
    path = out.value
    ctypes.windll.ole32.CoTaskMemFree(out)
    return path


def _lnk_targets() -> dict[str, str]:
    """Start-menu shortcut name (lower-case) -> target exe."""
    import pythoncom
    from win32com.shell import shell

    out: dict[str, str] = {}
    for base in START_MENU_DIRS:
        for path in glob.glob(os.path.join(base, "**", "*.lnk"), recursive=True):
            try:
                link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER,
                                                  shell.IID_IShellLink)
                link.QueryInterface(pythoncom.IID_IPersistFile).Load(path)
                target = os.path.expandvars(link.GetPath(shell.SLGP_RAWPATH)[0])
            except Exception:
                continue
            if target.lower().endswith(".exe"):
                out[os.path.splitext(os.path.basename(path))[0].lower()] = target
    return out


def _start_apps() -> list[dict]:
    cmd = ["powershell", "-NoProfile", "-NonInteractive", "-Command",
           "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"]
    try:
        raw = subprocess.run(cmd, capture_output=True, text=True, timeout=20,
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout
        data = json.loads(raw or "[]")
        return data if isinstance(data, list) else [data]
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return []


class AppIndex:
    def __init__(self):
        self.apps: dict[str, AppEntry] = {}

    def refresh(self) -> list[AppEntry]:
        lnks = _lnk_targets()
        apps: dict[str, AppEntry] = {}
        for item in _start_apps():
            name, app_id = (item.get("Name") or "").strip(), (item.get("AppID") or "").strip()
            if not name or not app_id or JUNK.search(name):
                continue
            exe = lnks.get(name.lower(), "")
            m = re.match(r"^(\{[0-9A-Fa-f-]{36}\})\\(.+\.exe)$", app_id)
            if not exe and m:
                folder = _known_folder(m.group(1))
                exe = os.path.join(folder, m.group(2)) if folder else ""
            elif not exe and re.match(r"^[A-Za-z]:\\.+\.exe$", app_id):
                exe = app_id
            apps[name.lower()] = AppEntry(name, app_id, exe)
        # desktop shortcuts that Get-StartApps missed
        for name, exe in lnks.items():
            if name not in apps and not JUNK.search(name):
                apps[name] = AppEntry(name.title(), "", exe)
        self.apps = apps
        return list(apps.values())

    def get(self, name: str) -> AppEntry | None:
        return self.apps.get(name.lower())

    # ---------------------------------------------------------------- windows <-> apps
    @staticmethod
    def matches(win: WindowInfo, app: AppEntry) -> bool:
        exe = win.exe.lower()
        if not exe:
            return False
        stem = os.path.splitext(os.path.basename(exe))[0]
        name = app.name.lower()
        tokens = [t for t in re.split(r"\W+", name) if t]
        name_like = stem == name.replace(" ", "") or (stem in tokens and len(stem) >= 4)
        if app.exe:
            # known exe: match on the exe, never on loose name words ("Chrome Remote Desktop" != Chrome)
            app_exe = app.exe.lower()
            if exe == app_exe:
                return True
            app_stem = os.path.splitext(os.path.basename(app_exe))[0]
            if app_stem not in ("update", "launcher", "squirrel") and stem == app_stem:
                return True
            # launcher-style installs (Discord's Update.exe starts app-x.y\Discord.exe)
            return os.path.dirname(exe).startswith(os.path.dirname(app_exe)) and name_like
        if "!" in app.app_id:  # Store app: package family name appears in the install path
            package = app.app_id.split("!")[0].split("_")[0].lower()
            if package and package in exe:
                return True
        return name_like

    def app_for_window(self, win: WindowInfo) -> AppEntry | None:
        for app in self.apps.values():
            if self.matches(win, app):
                return app
        return None

    def windows_for(self, name: str) -> list[WindowInfo]:
        app = self.get(name)
        if app is None:
            return []
        out = []
        for w in win32.list_app_windows():
            if self.matches(w, app):
                w.app_name = app.name
                out.append(w)
        return out

    def launch(self, name: str, timeout: float = 12.0) -> WindowInfo | None:
        """Start the app, wait for its window, and put it on the monitor the cursor is on."""
        app = self.get(name)
        if app is None:
            return None
        before = {w.hwnd for w in win32.list_app_windows()}
        target_mon = win32.cursor_monitor()
        timing.sent()
        if app.app_id:
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app.app_id}"])
        elif app.exe:
            os.startfile(app.exe)
        else:
            return None
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            time.sleep(0.25)
            for w in win32.list_app_windows():
                if w.hwnd not in before and self.matches(w, app):
                    time.sleep(0.4)  # let it finish placing itself
                    if win32.monitor_of_window(w.hwnd).device != target_mon.device:
                        win32.move_to_monitor(w.hwnd, target_mon, maximise=False)
                    w.app_name = app.name
                    return w
        return None


BROWSER_CHOICES = {"chrome": "chrome.exe", "edge": "msedge.exe"}


def app_path(exe: str) -> str:
    """The full path of an installed program (Windows' App Paths list), or ''."""
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as k:
                path = str(winreg.QueryValueEx(k, "")[0]).strip('"')
            if path and os.path.isfile(path):
                return path
        except OSError:
            continue
    return ""


def chosen_browser(choice: str | None) -> tuple[str, str]:
    """(exe name, full path) of the browser Companion uses: the one picked in Settings › Apps
    (Chrome by default) if it's installed, else Windows' default. The path is '' for the default."""
    exe = BROWSER_CHOICES.get((choice or "").lower(), "")
    path = app_path(exe) if exe else ""
    if path:
        return exe, path
    return default_browser_exe(), ""


def default_browser_exe() -> str:
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice")
        prog_id = winreg.QueryValueEx(key, "ProgId")[0].lower()
    except OSError:
        return ""
    for prefix, exe in BROWSER_EXES.items():
        if prog_id.startswith(prefix):
            return exe
    return ""
