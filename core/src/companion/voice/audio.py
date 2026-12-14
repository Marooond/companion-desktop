"""Microphone capture with end-of-speech detection. The mic is open only while listening."""

from __future__ import annotations

import collections
import threading
import time
from typing import Callable

import numpy as np

SAMPLE_RATE = 16000
FRAME_MS = 30
FRAME = SAMPLE_RATE * FRAME_MS // 1000          # 480 samples


class MicError(RuntimeError):
    pass


def list_input_devices() -> list[str]:
    import sounddevice as sd
    return [d["name"] for d in sd.query_devices() if d["max_input_channels"] > 0]


def _find_device(name: str | None):
    if not name:
        return None
    import sounddevice as sd
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0 and name.lower() in d["name"].lower():
            return i
    return None  # saved device unplugged: fall back to the default


class _Resampler:
    """Device rate -> 16 kHz (most mics are 44.1/48 kHz; some drivers refuse 16 kHz directly)."""

    def __init__(self, rate: int):
        from math import gcd
        g = gcd(int(rate), SAMPLE_RATE)
        self.up, self.down = SAMPLE_RATE // g, int(rate) // g

    def __call__(self, block: np.ndarray) -> np.ndarray:
        if self.up == self.down:
            return block
        from scipy.signal import resample_poly
        return resample_poly(block.astype(np.float32), self.up, self.down).astype(np.int16)


_vad_lock = threading.Lock()


def _silero_path() -> str:
    """The Silero model file that ships with openWakeWord. Found without importing that package,
    which would pull in scikit-learn and SciPy (~90 MB) just to reach the file."""
    import importlib.util
    import os
    spec = importlib.util.find_spec("openwakeword")
    if spec is None or not spec.submodule_search_locations:
        raise MicError("The speech detector isn't installed (openwakeword package missing).")
    path = os.path.join(list(spec.submodule_search_locations)[0], "resources", "models", "silero_vad.onnx")
    with _vad_lock:
        if not os.path.exists(path):                     # first run only: fetch the ~2 MB model
            from openwakeword.utils import download_models
            download_models(model_names=["silero_vad"])
    return path


class SileroVAD:
    """Silero voice-activity model: speech probability for each 30 ms frame of 16 kHz int16 audio.
    Keeps the model's recurrent state between frames, so use one instance per recording."""

    def __init__(self, path: str):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.inter_op_num_threads = opts.intra_op_num_threads = 1
        self._session = ort.InferenceSession(path, sess_options=opts, providers=["CPUExecutionProvider"])
        self._sr = np.array(SAMPLE_RATE, dtype=np.int64)
        self._h = np.zeros((2, 1, 64), dtype=np.float32)
        self._c = np.zeros((2, 1, 64), dtype=np.float32)

    def predict(self, frame: np.ndarray) -> float:
        x = (frame.astype(np.float32) / 32767)[None, :]
        out, self._h, self._c = self._session.run(None, {"input": x, "h": self._h, "c": self._c, "sr": self._sr})
        return float(out[0][0])


def silero_vad() -> SileroVAD:
    return SileroVAD(_silero_path())


SPEECH_PROB = 0.5      # a frame counts as speech above this
SILENCE_PROB = 0.35    # and as silence below this (hysteresis avoids flicker)
MIN_RMS = 0.002        # quieter than this is silence whatever the model says


class Recorder:
    def __init__(self, device: str | None = None, on_level: Callable[[float], None] | None = None):
        self.device = device
        self.on_level = on_level or (lambda level: None)

    @staticmethod
    def warm_up() -> None:
        """Load the speech detector ahead of time (its import takes ~1.5 s) so the first
        press of the hotkey starts listening at once. Safe to call from any thread."""
        try:
            silero_vad()
        except Exception:
            pass   # reported properly when listening actually starts

    def record_utterance(self, start_timeout: float = 6.0, end_silence: float = 0.9, max_seconds: float = 25.0,
                         cancel: threading.Event | None = None,
                         on_speech_start: Callable[[], None] | None = None) -> np.ndarray | None:
        """Block until one utterance is captured. Returns float32 mono 16 kHz audio, or None if
        nobody spoke before start_timeout or it was cancelled."""
        import sounddevice as sd

        vad = silero_vad()
        cancel = cancel or threading.Event()
        dev = _find_device(self.device)
        frames: list[bytes] = []
        preroll: collections.deque[bytes] = collections.deque(maxlen=10)   # 300 ms before speech starts
        recent: collections.deque[bool] = collections.deque(maxlen=8)
        pending = np.zeros(0, dtype=np.int16)

        try:
            rate = SAMPLE_RATE
            try:
                stream = sd.RawInputStream(samplerate=rate, channels=1, dtype="int16", blocksize=FRAME, device=dev)
            except Exception:
                rate = int(sd.query_devices(dev, "input")["default_samplerate"])
                stream = sd.RawInputStream(samplerate=rate, channels=1, dtype="int16",
                                           blocksize=int(rate * FRAME_MS / 1000), device=dev)
            resample = _Resampler(rate)
            with stream:
                started = False
                silent_ms = 0
                t0 = time.monotonic()
                while not cancel.is_set():
                    data, _overflow = stream.read(stream.blocksize)
                    pending = np.concatenate([pending, resample(np.frombuffer(bytes(data), dtype=np.int16))])
                    while len(pending) >= FRAME:
                        frame, pending = pending[:FRAME], pending[FRAME:]
                        raw = frame.tobytes()
                        rms = float(np.sqrt(np.mean((frame.astype(np.float32) / 32768) ** 2)))
                        self.on_level(min(1.0, rms * 8))
                        prob = float(vad.predict(frame)) if rms >= MIN_RMS else 0.0
                        voiced = prob >= (SILENCE_PROB if started else SPEECH_PROB)
                        recent.append(voiced)
                        if not started:
                            preroll.append(raw)
                            if sum(recent) >= 4:          # ~120 ms of speech in the last 240 ms
                                started = True
                                frames.extend(preroll)
                                if on_speech_start:
                                    on_speech_start()
                            elif time.monotonic() - t0 > start_timeout:
                                return None
                            continue
                        frames.append(raw)
                        silent_ms = 0 if voiced else silent_ms + FRAME_MS
                        if silent_ms >= end_silence * 1000 or len(frames) * FRAME_MS >= max_seconds * 1000:
                            return self._to_float(frames)
                return None
        except sd.PortAudioError as exc:
            raise MicError(f"Microphone problem: {exc}") from exc
        finally:
            self.on_level(0.0)

    @staticmethod
    def _to_float(frames: list[bytes]) -> np.ndarray:
        return np.frombuffer(b"".join(frames), dtype=np.int16).astype(np.float32) / 32768.0
