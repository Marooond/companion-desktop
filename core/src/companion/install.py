"""Install the overlay as a desktop app for this user: a copy of the app plus Start-menu and desktop
shortcuts. No admin rights, nothing outside the user's own folders; `uninstall` takes it all away.

The app still runs its Python core from this project folder (the installer phase will bundle it).
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from .appinfo import APP_NAME

REPO = Path(__file__).resolve().parents[3]
BUILT_EXE = REPO / "shell" / "src-tauri" / "target" / "release" / "companion-shell.exe"
RUNTIME_DLLS = ("WebView2Loader.dll",)    # loads Windows' built-in WebView2 (dynamic with the GNU toolchain)
BROWSER_HOST = "companion-browser-host.exe"
BUILT_HOST = REPO / "shell" / "browser-host" / "target" / "release" / BROWSER_HOST


INSTALL_INFO = "install.json"      # beside the app: where this project folder is (the shell reads it)


class InstallError(RuntimeError):
    pass


@dataclass
class Places:
    app_dir: Path
    start_menu: Path
    desktop: Path

    @property
    def exe(self) -> Path:
        return self.app_dir / f"{APP_NAME}.exe"

    def shortcuts(self) -> list[Path]:
        return [self.start_menu / f"{APP_NAME}.lnk", self.desktop / f"{APP_NAME}.lnk"]


def _com() -> None:
    """COM on this thread. pythoncom only sets it up for the thread that first imports it."""
    import pythoncom
    pythoncom.CoInitialize()


def default_places() -> Places:
    import win32com.client
    _com()
    shell = win32com.client.Dispatch("WScript.Shell")
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    return Places(app_dir=local / "Programs" / APP_NAME,
                  start_menu=Path(shell.SpecialFolders("Programs")),
                  desktop=Path(shell.SpecialFolders("Desktop")))     # follows OneDrive-redirected desktops


def _running_from(path: Path) -> bool:
    import psutil
    target = str(path).lower()
    for p in psutil.process_iter(["exe"]):
        if (p.info.get("exe") or "").lower() == target:
            return True
    return False


def _shortcut(link: Path, target: Path) -> None:
    import win32com.client
    _com()
    link.parent.mkdir(parents=True, exist_ok=True)
    s = win32com.client.Dispatch("WScript.Shell").CreateShortcut(str(link))
    s.TargetPath = str(target)
    s.WorkingDirectory = str(target.parent)
    s.IconLocation = f"{target},0"
    s.Description = "Your desktop assistant"
    s.Save()


def install(places: Places | None = None, desktop: bool = True, built: Path = BUILT_EXE,
            host: Path = BUILT_HOST, project: Path = REPO) -> list[str]:
    places = places or default_places()
    if not built.exists():
        raise InstallError("The app isn't built yet. In the shell folder run `npm install` once, then "
                           "`npm run build`, and try again.")
    if _running_from(places.exe):
        raise InstallError(f"{APP_NAME} is running. Quit it from its tray icon, then install again.")
    places.app_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(built, places.exe)
    for dll in RUNTIME_DLLS:                       # the app can't start without these beside it
        src = built.parent / dll
        if not src.exists():
            raise InstallError(f"{dll} is missing from the build folder. Rebuild with `npm run build`.")
        shutil.copy2(src, places.app_dir / dll)
    # where to find the core, so moving this folder and installing again is all a move needs
    (places.app_dir / INSTALL_INFO).write_text(json.dumps({"project": str(project)}, indent=2), encoding="utf-8")
    done = [f"Installed {places.exe}"]
    if host.exists():                  # the browser helper's host (Settings › Apps sets it up)
        shutil.copy2(host, places.app_dir / BROWSER_HOST)
        done.append(f"Installed {places.app_dir / BROWSER_HOST}")
        from .browser.install import refresh_if_installed
        refresh_if_installed()
    else:
        done.append("The browser helper isn't built (cargo build in shell/browser-host): browsing will use "
                    "UI Automation only.")
    links = places.shortcuts() if desktop else places.shortcuts()[:1]
    for link in links:
        _shortcut(link, places.exe)
        done.append(f"Shortcut: {link}")
    return done


def uninstall(places: Places | None = None) -> list[str]:
    places = places or default_places()
    if _running_from(places.exe):
        raise InstallError(f"{APP_NAME} is running. Quit it from its tray icon, then uninstall again.")
    done = []
    for link in places.shortcuts():
        if link.exists():
            link.unlink()
            done.append(f"Removed {link}")
    from .browser.install import remove as remove_helper
    done += [line for line in remove_helper() if line != "Nothing to remove."]
    for f in [places.exe, places.app_dir / INSTALL_INFO, places.app_dir / BROWSER_HOST] + [places.app_dir / d for d in RUNTIME_DLLS]:
        if f.exists():
            f.unlink()
            done.append(f"Removed {f}")
    try:
        places.app_dir.rmdir()          # only if empty: never delete anything we didn't put there
    except OSError:
        pass
    _remove_autostart(places.exe)
    return done or ["Nothing to remove."]


def _remove_autostart(exe: Path) -> None:
    """Drop the 'Start with Windows' entry if it points at the copy we're removing."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                            winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
            i = 0
            while True:
                try:
                    name, value, _ = winreg.EnumValue(key, i)
                except OSError:
                    break
                if str(exe).lower() in str(value).lower():
                    winreg.DeleteValue(key, name)
                else:
                    i += 1
    except OSError:
        pass
