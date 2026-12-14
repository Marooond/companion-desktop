"""Text-to-speech with Piper. Speaks sentence by sentence and can be cut off instantly."""

from __future__ import annotations

import queue
import re
import threading
import time
from pathlib import Path
from typing import Callable

import numpy as np

from ..settings import Settings

BLOCK_SECONDS = 0.05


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
        if not text or self.settings.get("voice.text_only"):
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
        if self._voice is None:
            threading.Thread(target=self._quiet_load, name="tts-preload", daemon=True).start()

    def _quiet_load(self) -> None:
        try:
            self.ensure_voice()
        except Exception:
            pass

    def ensure_voice(self, name: str | None = None):
        name = name or self.settings.get("voice.tts_voice") or "en_GB-cori-medium"
        self._last_used = time.monotonic()
        with self._load_lock:
            if self._voice is not None and self._voice_name == name:
                return self._voice
            from piper import PiperVoice
            from piper.download_voices import download_voice
            self.models_dir.mkdir(parents=True, exist_ok=True)
            model = self.models_dir / f"{name}.onnx"
            if not model.exists():
                download_voice(name, self.models_dir)
            voice = self._voice = PiperVoice.load(model)
            self._voice_name = name
        self._start_watchdog()
        return voice

    @property
    def loaded(self) -> bool:
        return self._voice is not None

    def unload(self) -> None:
        """Free the voice (~80 MB). It reloads in under a second, while the user is still talking."""
        with self._load_lock:
            if not self._speaking.is_set() and self._q.empty():
                self._voice = None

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
                pass  # a voice problem must never take the assistant down
            finally:
                self._speaking.clear()
                self.on_level(0.0)
                self.on_state(False)
                if self._q.empty():
                    self._done.set()

    def _say(self, text: str, opts: dict | None = None) -> None:
        import sounddevice as sd
        from piper import SynthesisConfig

        from .audio import _find_device

        get = (lambda k, d: opts.get(k, d)) if opts else (lambda k, d: self.settings.get(f"voice.{k}", d))
        voice = self.ensure_voice(opts.get("voice") if opts else None)
        speed = float(get("speed", 1.0) or 1.0)
        volume = float(get("volume", 1.0) if get("volume", 1.0) is not None else 1.0)
        shift = pitch_factor(get("pitch", 0))
        # pitch: synthesise slower by the shift, then squeeze it back to length (raises the pitch)
        cfg = SynthesisConfig(length_scale=shift / max(0.5, min(2.0, speed)), volume=volume)
        rate = voice.config.sample_rate
        block = int(rate * BLOCK_SECONDS)
        device = _find_device(self.settings.get("voice.output_device"), "output")
        with sd.OutputStream(samplerate=rate, channels=1, dtype="float32", device=device) as out:
            for chunk in voice.synthesize(text, syn_config=cfg):   # one sentence at a time
                if self._stop.is_set():
                    return
                if not self._speaking.is_set():
                    self._speaking.set()
                    self.on_state(True)
                audio = shift_pitch(chunk.audio_float_array.astype(np.float32), shift)
                for i in range(0, len(audio), block):
                    if self._stop.is_set():
                        return
                    piece = audio[i:i + block]
                    self.on_level(min(1.0, float(np.sqrt(np.mean(piece ** 2))) * 5))
                    out.write(piece.reshape(-1, 1))
            time.sleep(0.05)
