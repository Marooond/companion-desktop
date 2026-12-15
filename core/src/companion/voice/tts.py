"""Text-to-speech: Kokoro, Piper or Chatterbox (see catalog.py). Speaks a sentence at a time and
can be cut off instantly."""

from __future__ import annotations

import logging
import queue
import re
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

from ..settings import Settings

log = logging.getLogger(__name__)

BLOCK_SECONDS = 0.05
DEFAULT_VOICE = "kokoro:bf_emma"


def speakable(text: str, limit: int = 240) -> str:
    """What's fit to say out loud: no URLs, paths, code or markdown (SPEC Part C §9)."""
    t = re.sub(r"```.*?```", " ", text, flags=re.S)
    t = re.sub(r"`[^`]*`", " ", t)
    t = re.sub(r"https?://\S+|www\.\S+", "the link", t)
    t = re.sub(r"[A-Za-z]:\\\S+", "the file", t)
    t = re.sub(r"[*_#>|\[\]{}]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > limit:
        cut = t[:limit].rsplit(". ", 1)[0]
        t = (cut if len(cut) > 40 else t[:limit].rsplit(" ", 1)[0]) + "."
    return t


def pitch_factor(semitones) -> float:
    try:
        st = max(-4, min(4, int(semitones or 0)))
    except (TypeError, ValueError):
        st = 0
    return 2 ** (st / 12)


def shift_pitch(audio: np.ndarray, factor: float) -> np.ndarray:
    """Resample by 1/factor: shorter and higher when factor > 1. (Paired with a matching
    slow-down at synthesis, so the speed stays as chosen.)"""
    if abs(factor - 1) < 1e-3 or len(audio) < 2:
        return audio
    n = max(1, int(round(len(audio) / factor)))
    return np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)


class Speaker:
    def __init__(self, settings: Settings, models_dir: Path,
                 on_level: Callable[[float], None] | None = None,
                 on_state: Callable[[bool], None] | None = None):
        self.settings = settings
        self.models_dir = models_dir / "piper"
        self._kokoro = None              # the shared Kokoro model, while loaded
        self._fallback = None            # the default voice, while a chosen one warms up
        self.on_level = on_level or (lambda level: None)
        self.on_state = on_state or (lambda speaking: None)
        self._voice = None
        self._voice_name = ""
        self._load_lock = threading.Lock()
        self._last_used = 0.0
        self._watchdog: threading.Thread | None = None
        self._q: queue.Queue[tuple[str, dict | None] | None] = queue.Queue()
        self._stop = threading.Event()
        self._speaking = threading.Event()
        self._done = threading.Event()
        self._done.set()
        self._thread = threading.Thread(target=self._run, name="tts", daemon=True)
        self._thread.start()

    # ---------------------------------------------------------------- public
    @property
    def speaking(self) -> bool:
        return self._speaking.is_set()

    def speak(self, text: str) -> None:
        """Say it (replacing anything still queued). Returns immediately."""
        text = speakable(text)
        if not text or self.settings.get("voice.reply") == "text":     # text reply mode: never speaks
            return
        self.stop()
        self._done.clear()
        self._q.put((text, None))

    def preview(self, text: str, voice: str, speed: float, pitch: int, volume: float) -> None:
        """Settings' play button: say `text` with these choices, without saving them."""
        self.stop()
        self._done.clear()
        self._q.put((text, {"voice": voice, "speed": speed, "pitch": pitch, "volume": volume}))

    def stop(self) -> None:
        while not self._q.empty():
            try:
                self._q.get_nowait()
            except queue.Empty:
                break
        if self._speaking.is_set():
            self._stop.set()

    def wait(self, timeout: float = 30.0) -> bool:
        return self._done.wait(timeout)

    def preload_async(self) -> None:
        wanted = self.settings.get("voice.tts_voice") or DEFAULT_VOICE
        if self._voice is None or self._voice_name != wanted:
            threading.Thread(target=self._quiet_load, name="tts-preload", daemon=True).start()

    def _quiet_load(self) -> None:
        try:
            self.ensure_voice()
        except Exception:
            pass

    def ensure_voice(self, name: str | None = None):
        """The engine for this voice, loading (and the first time, downloading) it if needed."""
        from . import catalog, engines
        name = name or self.settings.get("voice.tts_voice") or DEFAULT_VOICE
        self._last_used = time.monotonic()
        with self._load_lock:
            if self._voice is not None and self._voice_name == name:
                return self._voice
            catalog.download(name)
            kind = catalog.engine_of(name)
            if kind == "kokoro":
                voice = engines.KokoroEngine(self._kokoro_model(), name.split(":", 1)[1])
            elif kind == "chatterbox":
                from . import accents
                voice = accents.engine(name)
            else:
                voice = engines.PiperEngine(self.models_dir / f"{name}.onnx")
                if catalog.engine_of(DEFAULT_VOICE) != "kokoro" or self._fallback is None:
                    self._kokoro = None      # nothing else needs the Kokoro model
            old, self._voice, self._voice_name = self._voice, voice, name
            # leaving the accent voices for good (not just a preview of another): free the GPU
            if (old is not None and hasattr(old, "close") and kind != "chatterbox"
                    and catalog.engine_of(self.settings.get("voice.tts_voice") or DEFAULT_VOICE) != "chatterbox"):
                old.close()
        self._start_watchdog()
        return voice

    def _kokoro_model(self):
        from . import catalog, engines
        if self._kokoro is None:
            self._kokoro = engines.KokoroModel(catalog.kokoro_dir())
        return self._kokoro

    def fallback_voice(self):
        """The default voice, for when the chosen one can't speak yet (still warming up, or broken)."""
        from . import catalog, engines
        with self._load_lock:
            if self._fallback is None:
                catalog.download(DEFAULT_VOICE)
                self._fallback = engines.KokoroEngine(self._kokoro_model(), DEFAULT_VOICE.split(":", 1)[1])
            return self._fallback

    def _voice_for(self, name: str | None, preview: bool):
        """The voice to speak with now: the chosen one, or the default if that one can't speak yet.
        A preview waits for a warming voice instead, since hearing that voice is the point."""
        chosen = name or self.settings.get("voice.tts_voice") or DEFAULT_VOICE
        try:
            voice = self.ensure_voice(name)
        except Exception:
            if chosen == DEFAULT_VOICE:
                raise
            log.warning("voice %s failed to load; using the default", chosen, exc_info=True)
            return self.fallback_voice()
        if getattr(voice, "ready", True):
            return voice
        if preview:
            voice.wait_ready(stop=self._stop)
            return voice
        return self.fallback_voice()

    @property
    def loaded(self) -> bool:
        return self._voice is not None

    def unload(self) -> None:
        """Free the voice (~80 MB). It reloads in under a second, while the user is still talking."""
        with self._load_lock:
            if not self._speaking.is_set() and self._q.empty():
                if hasattr(self._voice, "close"):
                    self._voice.close()      # the accent voices' speech server
                self._voice = None
                self._kokoro = None
                self._fallback = None

    def _start_watchdog(self) -> None:
        if self._watchdog and self._watchdog.is_alive():
            return
        from .stt import IDLE_UNLOAD   # same idle periods as the speech model (SPEC Part F)

        def watch():
            while self._voice is not None:
                time.sleep(15)
                limit = IDLE_UNLOAD.get(self.settings.get("performance.mode") or "balanced")
                if limit is not None and time.monotonic() - self._last_used > limit:
                    self.unload()
        self._watchdog = threading.Thread(target=watch, name="tts-idle", daemon=True)
        self._watchdog.start()

    # ---------------------------------------------------------------- worker
    def _run(self) -> None:
        while True:
            item = self._q.get()
            if item is None:
                return
            self._stop.clear()
            try:
                self._say(*item)
            except Exception:
                log.warning("speaking failed", exc_info=True)  # never takes the assistant down
            finally:
                self._speaking.clear()
                self.on_level(0.0)
                self.on_state(False)
                if self._q.empty():
                    self._done.set()

    def _say(self, text: str, opts: dict | None = None) -> None:
        import sounddevice as sd

        from .audio import _find_device

        get = (lambda k, d: opts.get(k, d)) if opts else (lambda k, d: self.settings.get(f"voice.{k}", d))
        voice = self._voice_for(opts.get("voice") if opts else None, preview=bool(opts))
        if self._stop.is_set():
            return
        speed = float(get("speed", 1.0) or 1.0)
        volume = float(get("volume", 1.0) if get("volume", 1.0) is not None else 1.0)
        shift = pitch_factor(get("pitch", 0)) if getattr(voice, "adjustable", True) else 1.0
        # pitch: synthesise slower by the shift, then squeeze it back to length (raises the pitch)
        length_scale = shift / max(0.5, min(2.0, speed))
        rate = voice.sample_rate
        block = int(rate * BLOCK_SECONDS)
        device = _find_device(self.settings.get("voice.output_device"), "output")
        with sd.OutputStream(samplerate=rate, channels=1, dtype="float32", device=device) as out:
            for chunk in voice.chunks(text, length_scale, volume):   # a sentence at a time
                if self._stop.is_set():
                    return
                if not self._speaking.is_set():
                    self._speaking.set()
                    self.on_state(True)
                audio = shift_pitch(chunk, shift)
                for i in range(0, len(audio), block):
                    if self._stop.is_set():
                        return
                    piece = audio[i:i + block]
                    self.on_level(min(1.0, float(np.sqrt(np.mean(piece ** 2))) * 5))
                    out.write(piece.reshape(-1, 1))
            time.sleep(0.05)
