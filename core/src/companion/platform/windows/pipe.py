"""The named pipe the browser helper's host connects to.

- Its name is random for each run and written to the user's own app-data folder, where the host
  reads it: another account can't guess it, so it can't stand in for the core.
- Only this Windows account may open it (an explicit access list), never from another computer.
- Each client must be our host program; anything else is turned away.
- Frames are a 4-byte little-endian length and that many bytes of JSON.
"""

from __future__ import annotations

import os
import secrets
import struct
import threading
from pathlib import Path
from typing import Callable

import ntsecuritycon
import pywintypes
import win32api
import win32con
import win32file
import win32pipe
import win32security

HOST_EXE = "companion-browser-host.exe"
MAX_FRAME = 64 * 1024 * 1024
ERROR_PIPE_CONNECTED = 535
FIRST_INSTANCE = 0x00080000          # FILE_FLAG_FIRST_PIPE_INSTANCE
REJECT_REMOTE = 0x00000008           # PIPE_REJECT_REMOTE_CLIENTS


def name_file() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "Companion" / "browser-pipe"


def _only_me() -> win32security.SECURITY_ATTRIBUTES:
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    dacl = win32security.ACL()
    dacl.AddAccessAllowedAce(win32security.ACL_REVISION, ntsecuritycon.GENERIC_ALL, sid)
    sd = win32security.SECURITY_DESCRIPTOR()
    sd.SetSecurityDescriptorDacl(1, dacl, 0)
    sa = win32security.SECURITY_ATTRIBUTES()
    sa.SECURITY_DESCRIPTOR = sd
    return sa


def is_our_host(pid: int) -> bool:
    try:
        import psutil
        return Path(psutil.Process(pid).exe()).name.lower() == HOST_EXE
    except Exception:
        return False


class PipeConnection:
    def __init__(self, handle, pid: int):
        self.h = handle
        self.pid = pid
        self._closed = False

    def _read(self, n: int) -> bytes | None:
        out = b""
        while len(out) < n:
            try:
                _, data = win32file.ReadFile(self.h, n - len(out))
            except pywintypes.error:
                return None
            if not data:
                return None
            out += data
        return out

    def read_frame(self) -> bytes | None:
        head = self._read(4)
        if head is None:
            return None
        (n,) = struct.unpack("<I", head)
        if n > MAX_FRAME:
            self.close()
            return None
        return self._read(n) if n else b""

    def write_frame(self, data: bytes) -> None:
        try:
            win32file.WriteFile(self.h, struct.pack("<I", len(data)) + data)
        except pywintypes.error as exc:
            raise OSError(str(exc)) from exc

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            win32pipe.DisconnectNamedPipe(self.h)
        except pywintypes.error:
            pass
        try:
            win32file.CloseHandle(self.h)
        except pywintypes.error:
            pass


class PipeServer:
    def __init__(self, on_connection: Callable[[PipeConnection], None],
                 allowed: Callable[[int], bool] = is_our_host, file: Path | None = None):
        self.on_connection = on_connection
        self.allowed = allowed
        self.file = file or name_file()
        self.name = f"companion-browser-{secrets.token_hex(12)}"
        self.path = rf"\\.\pipe\{self.name}"
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._sa = _only_me()

    def start(self) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(self.name, encoding="ascii")
        os.replace(tmp, self.file)
        self._thread = threading.Thread(target=self._accept, name="browser-pipe", daemon=True)
        self._thread.start()

    def _create(self, first: bool):
        return win32pipe.CreateNamedPipe(
            self.path,
            win32pipe.PIPE_ACCESS_DUPLEX | (FIRST_INSTANCE if first else 0),
            win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_READMODE_BYTE | win32pipe.PIPE_WAIT | REJECT_REMOTE,
            win32pipe.PIPE_UNLIMITED_INSTANCES, 65536, 65536, 0, self._sa)

    def _accept(self) -> None:
        first = True
        while not self._stop.is_set():
            try:
                h = self._create(first)
            except pywintypes.error:
                if first:            # someone else holds this name: don't share it
                    return
                self._stop.wait(1.0)
                continue
            first = False
            try:
                win32pipe.ConnectNamedPipe(h, None)
            except pywintypes.error as exc:
                if exc.winerror != ERROR_PIPE_CONNECTED:
                    win32file.CloseHandle(h)
                    continue
            if self._stop.is_set():
                win32file.CloseHandle(h)
                return
            try:
                pid = win32pipe.GetNamedPipeClientProcessId(h)
            except pywintypes.error:
                pid = 0
            conn = PipeConnection(h, pid)
            if not self.allowed(pid):
                conn.close()
                continue
            threading.Thread(target=self.on_connection, args=(conn,), name="browser-link", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        try:
            if self.file.read_text(encoding="ascii").strip() == self.name:
                self.file.unlink()
        except OSError:
            pass
        try:                          # wake the accept loop
            win32file.CloseHandle(win32file.CreateFile(self.path, win32file.GENERIC_READ, 0, None,
                                                       win32file.OPEN_EXISTING, 0, None))
        except pywintypes.error:
            pass
