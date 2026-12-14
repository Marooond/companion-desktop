"""Scottish and Irish voices: an optional extra that runs Chatterbox Turbo on an NVIDIA GPU.

Chatterbox needs older libraries than the app (numpy 1.x, torch 2.6), so it lives in its own Python
environment under %LOCALAPPDATA%\\Companion\\accent-voices (about 9 GB with its model), installed
once from Settings or with `companion voices install`. The app talks to it through a small speech
server (accent_server.py) that starts in the background when one of these voices is chosen. It
takes about half a minute to warm up; until then replies use the default voice rather than make you
wait. It closes after the same idle time as the speech-recognition model.

Each voice is copied from about 15 seconds of a volunteer speaker in the OpenSLR 83 recordings
(CC BY-SA 4.0), fetched at install time straight into the folder above. Nothing goes in the repo.
"""

from __future__ import annotations

import base64
import io
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import wave
import zipfile
from pathlib import Path
from typing import Callable, Iterator

import numpy as np

from ..settings.paths import local_data_dir, logs_dir
from .catalog import Voice
from .engines import paced, pieces

CHATTERBOX = "chatterbox-tts==0.1.7"
TORCH_INDEX = "https://download.pytorch.org/whl/cu124"
OPENSLR = "https://www.openslr.org/resources/83/"
SERVER = Path(__file__).with_name("accent_server.py")
INSTALL_GB = 9            # environment ~5.2 GB + model ~3.8 GB, measured
FREE_GB_NEEDED = 12       # with room for the download itself
SAMPLE_RATE = 24000
WARM_TIMEOUT = 180        # cold start is ~30 s; the very first run on a slow disk can be longer
PIECE_TIMEOUT = 60
USER_AGENT = "Companion-desktop-assistant"

VOICES = (
    Voice("cbx:scottish_female", "Isla", "Scottish", "female", "chatterbox", True),
    Voice("cbx:scottish_male", "Callum", "Scottish", "male", "chatterbox", True),
    Voice("cbx:irish_male", "Cian", "Irish", "male", "chatterbox", True),
)
_BY_ID = {v.id: v for v in VOICES}
# voice -> (OpenSLR 83 set, speaker): the cleanest recordings of each set, by measured signal-to-noise
SOURCES = {
    "scottish_female": ("scottish_english_female", "07049"),
    "scottish_male": ("scottish_english_male", "08784"),
    "irish_male": ("irish_english_male", "04310"),
}
ATTRIBUTION = """\
The reference recordings in refs/ are cut from the "Crowdsourced high-quality UK and Ireland English
Dialect speech data set" (OpenSLR 83, https://www.openslr.org/83/) by Isin Demirsahin, Oddur
Kjartansson, Alexander Gutkin and Clara Rivera, published under CC BY-SA 4.0
(https://creativecommons.org/licenses/by-sa/4.0/). Speakers used: {speakers}.
They were trimmed, joined and level-matched. The voices are made with Chatterbox Turbo by Resemble AI
(MIT licence), whose output carries Resemble's inaudible Perth watermark.
"""


# ---------------------------------------------------------------- catalogue
def home() -> Path:
    return local_data_dir() / "accent-voices"


def python_exe() -> Path:
    env = home() / "env"
    return env / "Scripts" / "python.exe" if sys.platform == "win32" else env / "bin" / "python"


def name_of(voice_id: str) -> str:
    return voice_id.split(":", 1)[1] if voice_id.startswith("cbx:") else voice_id


def voices() -> list[Voice]:
    return list(VOICES)


def known(voice_id: str) -> bool:
    return voice_id in _BY_ID


def _marker() -> Path:
    return home() / "installed.json"


def installed(voice_id: str) -> bool:
    return (known(voice_id) and _marker().is_file() and python_exe().is_file()
            and (home() / "conds" / f"{name_of(voice_id)}.pt").is_file())


def has_nvidia_gpu() -> bool:
    if shutil.which("nvidia-smi"):
        return True
    system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
    return system.is_file()


def available() -> tuple[bool, str]:
    """Can these voices be used (or installed) here, and if not, why not, in a few words."""
    if any(installed(v.id) for v in VOICES):
        return True, ""
    if sys.platform != "win32":
        return False, "Only on Windows for now."
    if not has_nvidia_gpu():
        return False, "Needs an NVIDIA graphics card."
    return True, f"One-time install, about {INSTALL_GB} GB."


def download(voice_id: str) -> None:
    """Voices are fetched one at a time for the other engines; these come as one install."""
    if not installed(voice_id):
        raise OSError("The Scottish and Irish voices aren't installed yet. Install them in Settings → Voice.")


# ---------------------------------------------------------------- install
Progress = Callable[[str], None]


def _uv() -> str | None:
    found = shutil.which("uv")
    if found:
        return found
    for p in (Path.home() / ".local" / "bin" / "uv.exe", Path.home() / ".cargo" / "bin" / "uv.exe"):
        if p.is_file():
            return str(p)
    return None


def _run(cmd: list[str], what: str, timeout: float) -> None:
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    log = logs_dir() / "accent-voices-install.log"
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(f"\n$ {' '.join(cmd)}\n")
        fh.flush()
        try:
            r = subprocess.run(cmd, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                               timeout=timeout, creationflags=flags)
        except subprocess.TimeoutExpired:
            raise OSError(f"{what} took too long and was stopped. Try again; it carries on where it left off.")
    if r.returncode != 0:
        raise OSError(f"{what} failed (details in {log}).")


def install(progress: Progress = lambda text: None) -> None:
    """Set up the environment, reference recordings and model. Safe to re-run: finished steps are
    skipped, so an interrupted install carries on where it stopped."""
    ok, why = available()
    if not ok:
        raise OSError(why)
    root = home()
    root.mkdir(parents=True, exist_ok=True)
    free_gb = shutil.disk_usage(root).free / 1e9
    if not _marker().is_file() and free_gb < FREE_GB_NEEDED:
        raise OSError(f"Not enough disk space: these voices need about {FREE_GB_NEEDED} GB free on that "
                      f"drive and there's {free_gb:.0f} GB.")
    uv = _uv()
    env = root / "env"
    if not python_exe().is_file():
        progress("Setting up a separate Python environment…")
        if uv:
            _run([uv, "venv", str(env), "--python", "3.12", "--seed"], "Setting up the environment", 900)
        else:
            _run([sys.executable, "-m", "venv", str(env)], "Setting up the environment", 900)
    if not (root / ".packages-ok").is_file():
        progress("Downloading the speech engine (about 3 GB; this is the slow part)…")
        pkgs = [CHATTERBOX, "setuptools<81"]
        if uv:
            cmd = [uv, "pip", "install", "--python", str(python_exe()), *pkgs, "--extra-index-url", TORCH_INDEX,
                   "--index-strategy", "unsafe-best-match"]
        else:
            cmd = [str(python_exe()), "-m", "pip", "install", *pkgs, "--extra-index-url", TORCH_INDEX]
        _run(cmd, "Installing the speech engine", 3 * 3600)
        (root / ".packages-ok").write_text("ok", encoding="utf-8")
    refs = root / "refs"
    refs.mkdir(exist_ok=True)
    for voice, (dataset, speaker) in SOURCES.items():
        out = refs / f"{voice}.wav"
        if not out.is_file():
            progress(f"Fetching the {_BY_ID['cbx:' + voice].accent} reference recordings…")
            fetch_reference(dataset, speaker, out)
    (root / "ATTRIBUTION.txt").write_text(ATTRIBUTION.format(
        speakers=", ".join(f"{d} {s}" for d, s in SOURCES.values())), encoding="utf-8")
    if not all((root / "conds" / f"{v}.pt").is_file() for v in SOURCES):
        progress("Downloading the voice model (about 4 GB) and learning each voice…")
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        with open(logs_dir() / "accent-voices-install.log", "a", encoding="utf-8") as err:
            r = subprocess.run([str(python_exe()), "-I", str(SERVER), "--home", str(root), "--prepare"],
                               stdout=subprocess.PIPE, stderr=err, stdin=subprocess.DEVNULL,
                               env=_server_env(), timeout=3 * 3600, creationflags=flags)
        last = _last_json(r.stdout)
        if "prepared" not in last:
            raise OSError(f"The voice model didn't start: {last.get('fatal') or 'no reply'}.")
    _marker().write_text(json.dumps({"engine": CHATTERBOX, "voices": sorted(SOURCES),
                                     "installed": time.strftime("%Y-%m-%d")}), encoding="utf-8")
    progress("Done.")


def remove() -> None:
    """Delete the whole extra (environment, model and recordings)."""
    shutdown()
    root = home()
    if root.exists():
        shutil.rmtree(root)


def _last_json(raw: bytes) -> dict:
    for line in reversed(raw.decode("utf-8", "replace").splitlines()):
        try:
            return json.loads(line)
        except ValueError:
            continue
    return {}


# ---------------------------------------------------------------- reference recordings
class RangeFile(io.RawIOBase):
    """A remote file read with HTTP Range requests, so zipfile can pull single recordings out of a
    several-hundred-MB archive without downloading all of it."""

    def __init__(self, url: str, block: int = 256 * 1024):
        self.url, self.block, self.pos = url, block, 0
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=30) as r:
            self.size = int(r.headers["Content-Length"])
        self._cache: dict[int, bytes] = {}

    def seekable(self) -> bool:
        return True

    def readable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, off: int, whence: int = 0) -> int:
        self.pos = off if whence == 0 else self.pos + off if whence == 1 else self.size + off
        return self.pos

    def _block(self, i: int) -> bytes:
        if i not in self._cache:
            start, end = i * self.block, min(self.size, (i + 1) * self.block) - 1
            req = urllib.request.Request(self.url, headers={"Range": f"bytes={start}-{end}", "User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as r:
                if r.status != 206:
                    raise OSError("the recordings server doesn't support partial downloads")
                self._cache[i] = r.read()
        return self._cache[i]

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = self.size - self.pos
        out = bytearray()
        while n > 0 and self.pos < self.size:
            i, o = divmod(self.pos, self.block)
            chunk = self._block(i)[o:o + n]
            out += chunk
            self.pos += len(chunk)
            n -= len(chunk)
        return bytes(out)

    def readinto(self, b) -> int:
        data = self.read(len(b))
        b[:len(data)] = data
        return len(data)


def build_reference(clips: list[np.ndarray], sr: int, target_s: float = 14.0) -> np.ndarray:
    """Join a speaker's clips into one ~15 s reference: each trimmed of silence, 3-9 s long,
    0.35 s apart, peak-normalised to 0.9. Chatterbox needs more than 5 s."""
    parts: list[np.ndarray] = []
    total = 0.0
    for a in clips:
        level = 20 * np.log10(np.abs(a) + 1e-9)
        idx = np.where(level > -40)[0]
        if len(idx) == 0:
            continue
        a = a[max(0, idx[0] - int(0.1 * sr)): idx[-1] + int(0.15 * sr)]
        d = len(a) / sr
        if not 3.0 <= d <= 9.0:
            continue
        parts += [a, np.zeros(int(0.35 * sr), np.float32)]
        total += d
        if total >= target_s:
            break
    if total < 6.0:
        raise OSError("not enough clean recording for that voice")
    out = np.concatenate(parts).astype(np.float32)
    return out / max(1e-6, float(np.abs(out).max())) * 0.9


def fetch_reference(dataset: str, speaker: str, out: Path) -> None:
    z = zipfile.ZipFile(RangeFile(f"{OPENSLR}{dataset}.zip"))
    names = sorted(n for n in z.namelist() if n.endswith(".wav") and f"_{speaker}_" in n)
    clips, sr = [], 48000
    for n in names[:40]:
        with wave.open(io.BytesIO(z.read(n))) as w:
            sr = w.getframerate()
            clips.append(np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768)
        if sum(len(c) for c in clips) / sr > 60:
            break
    audio = build_reference(clips, sr)
    part = out.with_suffix(".part")
    with wave.open(str(part), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((audio * 32767).astype(np.int16).tobytes())
    os.replace(part, out)


# ---------------------------------------------------------------- the speech server
def _server_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "VIRTUAL_ENV", "COMPANION_"))}
    env["HF_HUB_CACHE"] = str(home() / "hf")
    env["HF_HUB_DISABLE_TELEMETRY"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


class Sidecar:
    """One running speech server. Requests are numbered; answers come back in order."""

    def __init__(self, voice: str, cmd: list[str] | None = None):
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        cmd = cmd or [str(python_exe()), "-I", str(SERVER), "--home", str(home()), "--voice", voice,
                      "--parent", str(os.getpid())]
        self._log = open(logs_dir() / "accent-voices.log", "w", encoding="utf-8")
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._log,
                                     env=_server_env(), creationflags=flags)
        self.ready = threading.Event()
        self.failed: str | None = None
        self._cv = threading.Condition()
        self._results: dict[int, dict] = {}
        self._next = 0
        self._dropped = 0                     # answers up to this id are no longer wanted
        self._write_lock = threading.Lock()
        threading.Thread(target=self._read, name="accent-voices", daemon=True).start()

    def _read(self) -> None:
        assert self.proc.stdout is not None
        for raw in self.proc.stdout:
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if msg.get("ready"):
                self.ready.set()
            elif "fatal" in msg:
                self.failed = str(msg["fatal"])
            elif isinstance(msg.get("id"), int):
                with self._cv:
                    if msg["id"] > self._dropped:
                        self._results[msg["id"]] = msg
                    self._cv.notify_all()
        with self._cv:
            self.failed = self.failed or "the voice engine stopped"
            self._cv.notify_all()
        self.ready.set()                      # wake anyone waiting; `alive` says it isn't usable

    @property
    def alive(self) -> bool:
        return self.failed is None and self.proc.poll() is None

    def _write(self, obj: dict) -> None:
        with self._write_lock:
            assert self.proc.stdin is not None
            self.proc.stdin.write((json.dumps(obj) + "\n").encode("utf-8"))
            self.proc.stdin.flush()

    def submit(self, text: str, voice: str) -> int:
        with self._cv:
            self._next += 1
            rid = self._next
        self._write({"id": rid, "text": text, "voice": voice})
        return rid

    def result(self, rid: int, timeout: float = PIECE_TIMEOUT) -> np.ndarray:
        deadline = time.monotonic() + timeout
        with self._cv:
            while rid not in self._results:
                if not self.alive:
                    raise OSError(self.failed or "the voice engine stopped")
                left = deadline - time.monotonic()
                if left <= 0:
                    raise OSError("the voice engine took too long")
                self._cv.wait(min(left, 0.5))
            msg = self._results.pop(rid)
        if "error" in msg:
            raise OSError(msg["error"])
        return np.frombuffer(base64.b64decode(msg["audio"]), dtype=np.int16).astype(np.float32) / 32768

    def cancel(self, upto: int) -> None:
        with self._cv:
            self._dropped = max(self._dropped, upto)
            for k in [k for k in self._results if k <= upto]:
                del self._results[k]
        try:
            self._write({"cancel": upto})
        except OSError:
            pass

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()       # the server exits when its stdin closes
            self.proc.wait(5)
        except (OSError, subprocess.TimeoutExpired):
            # the environment's python.exe is a launcher with the real server as its child: end both
            if sys.platform == "win32":
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)], capture_output=True,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            self.proc.kill()
        finally:
            self._log.close()


_lock = threading.Lock()
_sidecar: Sidecar | None = None


def _get_sidecar(voice: str) -> Sidecar:
    global _sidecar
    with _lock:
        if _sidecar is None or not _sidecar.alive:
            if _sidecar is not None:
                _sidecar.close()
            _sidecar = Sidecar(voice)
        return _sidecar


def shutdown() -> None:
    """Stop the speech server (frees ~3 GB of graphics memory)."""
    global _sidecar
    with _lock:
        side, _sidecar = _sidecar, None
    if side is not None:
        side.close()


class AccentEngine:
    sample_rate = SAMPLE_RATE
    adjustable = False        # speed and pitch don't apply: Chatterbox has no rate control

    def __init__(self, voice_id: str, sidecar: Sidecar | None = None):
        self.voice = name_of(voice_id)
        self.side = sidecar or _get_sidecar(self.voice)

    @property
    def ready(self) -> bool:
        return self.side.ready.is_set() and self.side.alive

    def wait_ready(self, timeout: float = WARM_TIMEOUT, stop: threading.Event | None = None) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and not (stop and stop.is_set()):
            if self.side.ready.wait(0.2):
                break
        if not self.side.alive:
            raise OSError(f"The Scottish and Irish voices couldn't start: {self.side.failed}")
        return self.ready

    def chunks(self, text: str, length_scale: float, volume: float) -> Iterator[np.ndarray]:
        # Chatterbox takes ~0.5 s plus ~0.7 s per second of speech: pieces are joined so it never
        # falls behind mid-reply (measured: short lead-ins left 1-2 s silences after "Okay,")
        parts = paced(pieces(text))
        if not parts:
            return
        ids = [self.side.submit(p, self.voice) for p in parts]   # all at once: the GPU never waits
        try:
            for rid in ids:
                yield self.side.result(rid) * float(volume)
        finally:
            self.side.cancel(ids[-1])

    def close(self) -> None:
        shutdown()


def engine(voice_id: str) -> AccentEngine:
    if not installed(voice_id):
        download(voice_id)    # raises with the "install them in Settings" message
    return AccentEngine(voice_id)
