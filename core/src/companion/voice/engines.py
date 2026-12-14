"""The speech engines behind the voices (see catalog.py). Each one turns text into audio a sentence
or so at a time, so speaking starts before the whole reply is synthesised:

    engine.sample_rate
    engine.chunks(text, length_scale, volume) -> iterator of float32 mono arrays
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Iterator

import numpy as np

# the first piece is kept short so the first words come quickly; the rest go a sentence at a time
FIRST_PIECE_CHARS = 70


def pieces(text: str, longest_first: int = FIRST_PIECE_CHARS, lead: int = 20) -> list[str]:
    """Sentences, with a first sentence over `longest_first` characters split at its first comma or
    dash at least `lead` characters in."""
    parts = [p.strip() for p in re.split(r"(?<=[.!?…])\s+", text.strip()) if p.strip()]
    if parts and len(parts[0]) > longest_first:
        m = re.search(r"[,;:–—]\s", parts[0][lead:])
        if m:
            cut = lead + m.end()
            parts[0:1] = [parts[0][:cut].strip(), parts[0][cut:].strip()]
    return [p for p in parts if p]


def paced(parts: list[str], ratio: float = 0.8, slack: int = 10) -> list[str]:
    """Join pieces so each one lasts long enough to cover making the next, for an engine that's
    only a little faster than real time. A piece takes about `slack` characters' worth of fixed time
    plus `ratio` of its own length to make, so a short piece followed by a long one would leave a
    silence in the middle of the reply; joined, they come out as one smooth stretch instead."""
    out: list[str] = []
    for p in parts:
        out.append(p)
        while len(out) >= 2 and len(out[-2]) < ratio * len(out[-1]) + slack:
            last = out.pop()
            out[-1] = out[-1] + " " + last
    return out


class PiperEngine:
    def __init__(self, model: Path):
        from piper import PiperVoice
        self.voice = PiperVoice.load(model)
        self.sample_rate = self.voice.config.sample_rate

    def chunks(self, text: str, length_scale: float, volume: float) -> Iterator[np.ndarray]:
        from piper import SynthesisConfig
        cfg = SynthesisConfig(length_scale=length_scale, volume=volume)
        for chunk in self.voice.synthesize(text, syn_config=cfg):
            yield chunk.audio_float_array.astype(np.float32)


class KokoroModel:
    """The one Kokoro model (about 330 MB) that every Kokoro voice shares."""

    def __init__(self, folder: Path):
        from kokoro_onnx import Kokoro
        self.kokoro = Kokoro(str(folder / "kokoro-v1.0.onnx"), str(folder / "voices-v1.0.bin"))
        # the first synthesis is ~1.5 s slower than the rest (the runtime sets itself up), so pay
        # that here, while loading in the background, not when the first reply is due
        self.kokoro.create("Hi.", voice="bf_emma", speed=1.0, lang="en-gb")


class KokoroEngine:
    sample_rate = 24000

    def __init__(self, model: KokoroModel, voice: str):
        self.model = model
        self.voice = voice                                    # e.g. "bf_emma"
        self.lang = "en-gb" if voice.startswith("b") else "en-us"

    def chunks(self, text: str, length_scale: float, volume: float) -> Iterator[np.ndarray]:
        speed = max(0.5, min(2.0, 1.0 / max(0.25, length_scale)))
        for piece in pieces(text):
            audio, _ = self.model.kokoro.create(piece, voice=self.voice, speed=speed, lang=self.lang)
            yield (np.asarray(audio, dtype=np.float32) * float(volume))
