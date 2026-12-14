"""The voices offered in Settings, and where each one's model comes from.

Three engines, all running on this PC:
- Kokoro: natural-sounding British and American voices. One model (about 350 MB) serves them all.
- Piper: lighter voices, kept for the accents Kokoro doesn't have (Scottish, Northern English).
- Chatterbox (optional GPU extra): Scottish and Irish voices, copied from openly licensed
  recordings of real speakers. See `voice/accents.py`.

Models download the first time you preview or pick a voice, into the app-data folder.
"""

from __future__ import annotations

import os
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

from ..settings.paths import app_data_dir

SAMPLE = "Hi, I'm your assistant. Shall I open your music, or check tomorrow's weather?"

KOKORO_RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
KOKORO_FILES = ("kokoro-v1.0.onnx", "voices-v1.0.bin")


@dataclass(frozen=True)
class Voice:
    id: str
    name: str
    accent: str
    tone: str
    engine: str = "piper"          # kokoro | piper | chatterbox
    natural: bool = False          # the newer, more human-sounding engines

    @property
    def size_mb(self) -> int:
        return {"kokoro": 350, "piper": 63, "chatterbox": 0}[self.engine]


VOICES = (
    Voice("kokoro:bf_emma", "Emma", "British", "female", "kokoro", True),
    Voice("kokoro:bf_isabella", "Isabella", "British", "female", "kokoro", True),
    Voice("kokoro:bm_george", "George", "British", "male", "kokoro", True),
    Voice("kokoro:bm_fable", "Fable", "British", "male", "kokoro", True),
    Voice("kokoro:af_heart", "Heart", "American", "female", "kokoro", True),
    Voice("kokoro:af_bella", "Bella", "American", "female", "kokoro", True),
    Voice("kokoro:am_michael", "Michael", "American", "male", "kokoro", True),
    Voice("kokoro:am_fenrir", "Fenrir", "American", "male", "kokoro", True),
    Voice("en_GB-alba-medium", "Alba", "Scottish", "female"),
    Voice("en_GB-northern_english_male-medium", "Northern", "Northern English", "male"),
    Voice("en_GB-cori-medium", "Cori", "British", "female"),
    Voice("en_GB-alan-medium", "Alan", "British", "male"),
    Voice("en_US-ryan-medium", "Ryan", "American", "male"),
)
_BY_ID = {v.id: v for v in VOICES}


def engine_of(voice_id: str) -> str:
    if voice_id.startswith("kokoro:"):
        return "kokoro"
    if voice_id.startswith("cbx:"):
        return "chatterbox"
    return "piper"


def voices_dir() -> Path:
    return app_data_dir() / "models" / "piper"


def kokoro_dir() -> Path:
    return app_data_dir() / "models" / "kokoro"


def installed(voice_id: str) -> bool:
    engine = engine_of(voice_id)
    if engine == "kokoro":
        return all((kokoro_dir() / f).is_file() for f in KOKORO_FILES)
    if engine == "chatterbox":
        from . import accents
        return accents.installed(voice_id)
    d = voices_dir()
    return (d / f"{voice_id}.onnx").is_file() and (d / f"{voice_id}.onnx.json").is_file()


def is_known_voice(voice_id: str) -> bool:
    if not isinstance(voice_id, str) or "/" in voice_id or "\\" in voice_id or ".." in voice_id:
        return False
    if voice_id in _BY_ID:
        return True
    if engine_of(voice_id) == "chatterbox":
        from . import accents
        return accents.known(voice_id)
    return engine_of(voice_id) == "piper" and installed(voice_id)


def all_voices() -> list[Voice]:
    from . import accents
    return list(VOICES[:8]) + accents.voices() + list(VOICES[8:])


def listing() -> list[dict]:
    out = []
    for v in all_voices():
        d = {**asdict(v), "installed": installed(v.id), "size_mb": v.size_mb}
        if v.engine == "chatterbox":
            from . import accents
            d["available"], d["why"] = accents.available()
        else:
            d["available"], d["why"] = True, ""
        out.append(d)
    return out


def download(voice_id: str) -> None:
    """Fetch the model a voice needs, if it isn't here yet."""
    if installed(voice_id):
        return
    engine = engine_of(voice_id)
    if engine == "kokoro":
        d = kokoro_dir()
        d.mkdir(parents=True, exist_ok=True)
        for name in KOKORO_FILES:
            if not (d / name).is_file():
                _fetch(KOKORO_RELEASE + name, d / name)
    elif engine == "chatterbox":
        from . import accents
        accents.download(voice_id)
    else:
        from piper.download_voices import download_voice
        voices_dir().mkdir(parents=True, exist_ok=True)
        download_voice(voice_id, voices_dir())


def _fetch(url: str, path: Path) -> None:
    """Download to a .part file and rename it once complete, so a cut-off download never looks done."""
    part = path.with_suffix(path.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "Companion-desktop-assistant"})
    with urllib.request.urlopen(req, timeout=60) as resp, open(part, "wb") as fh:
        expected = int(resp.headers.get("Content-Length") or 0)
        while chunk := resp.read(1 << 20):
            fh.write(chunk)
    if expected and part.stat().st_size != expected:
        part.unlink(missing_ok=True)
        raise OSError(f"the download of {path.name} was cut short")
    os.replace(part, path)
