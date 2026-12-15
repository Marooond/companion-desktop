"""Setting up the browser helper, for this Windows user only (no admin rights):

1. a copy of the extension in the app-data folder, so it keeps working if the project moves;
2. the native-messaging host's manifest, naming the host program and the one extension allowed
   to start it;
3. a registry key per browser (HKCU) pointing at that manifest.

The user then loads the extension once in the browser (Developer mode → Load unpacked); the
browser won't let a program add an extension by itself. `remove` takes all of it away again.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from .helper import ORIGIN

HOST_NAME = "com.companion.browser"
HOST_EXE = "companion-browser-host.exe"
REPO = Path(__file__).resolve().parents[4]
SOURCE = REPO / "browser-extension"
BUILT_HOST = REPO / "shell" / "browser-host" / "target" / "release" / HOST_EXE
EXTENSION_FILES = ("manifest.json", "background.js", "page.js")
# where each browser looks for native-messaging hosts (HKCU)
KEYS = {
    "chrome": r"Software\Google\Chrome\NativeMessagingHosts",
    "edge": r"Software\Microsoft\Edge\NativeMessagingHosts",
    "brave": r"Software\BraveSoftware\Brave-Browser\NativeMessagingHosts",
    "chromium": r"Software\Chromium\NativeMessagingHosts",
}
EXTENSIONS_PAGE = {"edge": "edge://extensions", "chrome": "chrome://extensions", "brave": "brave://extensions"}


class HelperInstallError(RuntimeError):
    pass


def _local() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")


def extension_dir() -> Path:
    return _local() / "Companion" / "browser-extension"


def manifest_path() -> Path:
    return _local() / "Companion" / "browser-host" / f"{HOST_NAME}.json"


def installed_host() -> Path:
    return _local() / "Programs" / "Companion" / HOST_EXE


def host_exe() -> Path | None:
    """The installed copy if there is one, else the freshly built one."""
    for p in (installed_host(), BUILT_HOST):
        if p.exists():
            return p
    return None


def host_manifest(exe: Path) -> dict:
    return {"name": HOST_NAME, "description": "Companion desktop assistant: browser helper",
            "path": str(exe), "type": "stdio", "allowed_origins": [ORIGIN]}


class Registry:
    """HKCU, where each browser looks for its native-messaging hosts (tests swap in a dict)."""

    def set(self, path: str, value: str) -> None:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{path}\{HOST_NAME}") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, value)

    def get(self, path: str) -> str | None:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, rf"{path}\{HOST_NAME}") as k:
                return str(winreg.QueryValueEx(k, "")[0])
        except OSError:
            return None

    def delete(self, path: str) -> bool:
        import winreg
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, rf"{path}\{HOST_NAME}")
            return True
        except OSError:
            return False


REG = Registry()


def install(source: Path = SOURCE) -> dict:
    exe = host_exe()
    if exe is None:
        raise HelperInstallError("The browser helper isn't built yet. In the shell folder run `npm run build`, "
                                 "then try again.")
    missing = [f for f in EXTENSION_FILES if not (source / f).exists()]
    if missing:
        raise HelperInstallError(f"The extension's files are missing ({', '.join(missing)}).")
    ext = extension_dir()
    ext.mkdir(parents=True, exist_ok=True)
    for f in EXTENSION_FILES:
        shutil.copy2(source / f, ext / f)
    man = manifest_path()
    man.parent.mkdir(parents=True, exist_ok=True)
    man.write_text(json.dumps(host_manifest(exe), indent=2), encoding="utf-8")
    for key in KEYS.values():
        REG.set(key, str(man))
    return status()


def remove() -> list[str]:
    done = []
    for name, key in KEYS.items():
        if REG.delete(key):
            done.append(f"Unregistered from {name}")
    man = manifest_path()
    if man.exists():
        man.unlink()
        done.append(f"Removed {man}")
    ext = extension_dir()
    if ext.exists():
        for f in EXTENSION_FILES:
            (ext / f).unlink(missing_ok=True)
        try:
            ext.rmdir()                # only if empty: never delete what we didn't put there
        except OSError:
            pass
        done.append(f"Removed {ext}")
    return done or ["Nothing to remove."]


def status() -> dict:
    man = manifest_path()
    registered = [name for name, key in KEYS.items() if REG.get(key) == str(man)]
    exe = None
    if man.exists():
        try:
            exe = json.loads(man.read_text(encoding="utf-8")).get("path")
        except (OSError, ValueError):
            exe = None
    ok = bool(registered) and bool(exe) and Path(exe).exists() and (extension_dir() / "manifest.json").exists()
    return {"installed": ok, "registered": registered, "extension_dir": str(extension_dir()),
            "host": exe or ""}


def refresh_if_installed() -> None:
    """After an app update: keep the extension copy and the host path current."""
    if status()["installed"]:
        try:
            install()
        except HelperInstallError:
            pass


def browser_path(exe: str) -> str:
    """The full path of an installed browser (Windows' App Paths list)."""
    from ..platform.windows.apps import app_path
    return app_path(exe)


def open_setup(browser_exe: str = "", browser: str = "edge") -> None:
    """Show the extension folder, and the browser's extensions page where it's loaded."""
    subprocess.Popen(["explorer.exe", str(extension_dir())])
    page = EXTENSIONS_PAGE.get(browser)
    if browser_exe and page:
        subprocess.Popen([browser_exe, page])
