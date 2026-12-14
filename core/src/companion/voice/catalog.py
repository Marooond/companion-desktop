"""The voices offered in Settings: a short, curated list of clear single-speaker Piper voices.

Each is about 63 MB and downloads the first time you preview or pick it.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..settings.paths import app_data_dir

SAMPLE = "Hi, I'm your assistant. Shall I open your music, or check tomorrow's weather?"


@dataclass(frozen=True)
class Voice:
    id: str
    name: str
    accent: str
    tone: str


VOICES = (
    Voice("en_GB-cori-medium", "Cori", "British", "female"),
    Voice("en_GB-jenny_dioco-medium", "Jenny", "British", "female"),
    Voice("en_GB-alan-medium", "Alan", "British", "male"),
    Voice("en_GB-northern_english_male-medium", "Northern", "Northern English", "male"),
    Voice("en_GB-alba-medium", "Alba", "Scottish", "female"),
    Voice("en_US-amy-medium", "Amy", "American", "female"),
    Voice("en_US-lessac-medium", "Lessac", "American", "female"),
    Voice("en_US-kristin-medium", "Kristin", "American", "female"),
    Voice("en_US-ryan-medium", "Ryan", "American", "male"),
    Voice("en_US-joe-medium", "Joe", "American", "male"),
    Voice("en_US-john-medium", "John", "American", "male"),
)
_IDS = {v.id for v in VOICES}


def voices_dir():
    return app_data_dir() / "models" / "piper"


def installed(voice_id: str) -> bool:
    d = voices_dir()
    return (d / f"{voice_id}.onnx").is_file() and (d / f"{voice_id}.onnx.json").is_file()


def is_known_voice(voice_id: str) -> bool:
    return voice_id in _IDS or installed(voice_id)


def listing() -> list[dict]:
    return [{**asdict(v), "installed": installed(v.id)} for v in VOICES]
