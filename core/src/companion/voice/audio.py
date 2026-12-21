"""Microphone capture with end-of-speech detection. The mic is open only while listening."""

from __future__ import annotations

import collections
import re
import threading
import time
from typing import Any, Callable

import numpy as np

SAMPLE_RATE = 16000
FRAME_MS = 30
FRAME = SAMPLE_RATE * FRAME_MS // 1000          # 480 samples


class MicError(RuntimeError):
    pass


def list_input_devices() -> list[str]:
    return list_devices("input")


def list_devices(kind: str = "input") -> list[str]:
    """Device names for Settings, once each. Windows lists every device under several audio APIs;
    the WASAPI names are the full ones (the MME names are cut off at 31 characters)."""
    import sounddevice as sd
    key = "max_input_channels" if kind == "input" else "max_output_channels"
    devices = sd.query_devices()
    apis = sd.query_hostapis()
    wasapi = next((i for i, a in enumerate(apis) if "WASAPI" in a["name"]), None)
    pick = [d for d in devices if d[key] > 0 and (wasapi is None or d["hostapi"] == wasapi)]
    if not pick:
        pick = [d for d in devices if d[key] > 0]
    seen, out = set(), []
    for d in pick:
        if d["name"] not in seen:
            seen.add(d["name"])
            out.append(d["name"])
    return out


def _find_device(name: str | None, kind: str = "input"):
    if not name:
        return None
    import sounddevice as sd
    key = "max_input_channels" if kind == "input" else "max_output_channels"
    devices = list(enumerate(sd.query_devices()))
    for i, d in devices:                       # the exact name first, then a partial match
        if d[key] > 0 and d["name"].lower() == name.lower():
            return i
    for i, d in devices:
        if d[key] > 0 and (name.lower() in d["name"].lower() or d["name"].lower() in name.lower()):
            return i
    return None  # saved device unplugged: fall back to the default


def gate(sensitivity: float | None) -> tuple[float, float, float]:
    """Mic sensitivity (0 = only clear, close speech .. 1 = picks up quiet, distant speech) ->
    (quietest level that can count as speech, speech-start probability, speech-end probability)."""
    s = 0.5 if sensitivity is None else max(0.0, min(1.0, float(sensitivity)))
    min_rms = MIN_RMS * 4 ** (1 - 2 * s)            # 0.008 .. 0.002 .. 0.0005
    start = SPEECH_PROB + (0.5 - s) * 0.3           # 0.65 .. 0.5 .. 0.35
    return min_rms, start, start - (SPEECH_PROB - SILENCE_PROB)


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


class MicMeter:
    """Settings' live meter: opens the chosen mic and reports its loudness (RMS, 0..1) about
    20 times a second until stopped, or after `limit` seconds, whichever comes first."""

    def __init__(self, device: str | None, on_rms: Callable[[float], None], limit: float = 60.0):
        self.device, self.on_rms, self.limit = device, on_rms, limit
        self._stop = threading.Event()
        self.error: str | None = None
        self._thread = threading.Thread(target=self._run, name="mic-meter", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    @property
    def running(self) -> bool:
        return self._thread.is_alive() and not self._stop.is_set()

    def _run(self) -> None:
        import sounddevice as sd
        try:
            dev = _find_device(self.device)
            rate = int(sd.query_devices(dev, "input")["default_samplerate"])
            block = int(rate * 0.05)
            t0 = time.monotonic()
            with sd.RawInputStream(samplerate=rate, channels=1, dtype="int16", blocksize=block, device=dev) as s:
                while not self._stop.is_set() and time.monotonic() - t0 < self.limit:
                    data, _ = s.read(block)
                    x = np.frombuffer(bytes(data), dtype=np.int16).astype(np.float32) / 32768
                    self.on_rms(float(np.sqrt(np.mean(x * x))) if len(x) else 0.0)
        except Exception as exc:
            self.error = f"Couldn't open that microphone: {exc}"
        finally:
            self.on_rms(0.0)
            self._stop.set()


# a sentence that ends like this isn't finished: "open spotify and…", "snap it to the…"
TRAILING_WORDS = {"and", "then", "also", "or", "but", "to", "the", "a", "an", "into", "onto", "with", "of", "for",
                  "my", "so", "plus", "um", "uh", "erm", "er", "because", "after", "before", "at", "by", "from",
                  "your", "like"}


def sounds_unfinished(text: str) -> bool:
    t = (text or "").strip().lower()
    if not t:
        return False
    if re.search(r"(,|\.\.\.|…|-|—)$", t):
        return True
    words = re.findall(r"[a-z']+", t)
    return bool(words) and words[-1] in TRAILING_WORDS


class Endpointer:
    """Decides when you've finished talking.

    After `early_after` seconds of silence it starts transcribing in the background while still
    listening. At `end_silence` it stops if what you said sounds finished; if it ends mid-thought
    ("…and", "…to the", a trailing comma) it keeps listening for up to `wait_more` seconds of
    silence. Talking again throws the early transcript away and carries on as one utterance.
    """

    def __init__(self, end_silence: float, check: Callable[[np.ndarray], Any] | None = None,
                 unfinished: Callable[[Any], bool] | None = None, early_after: float = 0.6,
                 wait_more: float = 3.0, background: bool = True):
        self.end_ms = end_silence * 1000
        self.early_ms = min(early_after * 1000, self.end_ms)
        self.more_ms = max(wait_more * 1000, self.end_ms)
        self.check = check
        self.unfinished = unfinished or (lambda result: False)
        self.background = background
        self.silent_ms = 0
        self.cut: int | None = None          # frames to keep: the audio the early transcript saw
        self.extended = False                # waited longer because it sounded unfinished
        self._job: dict | None = None

    def step(self, voiced: bool, frames: list[bytes]) -> bool:
        """Feed one frame (after speech has started). True when the utterance is over."""
        if voiced:
            self.silent_ms, self._job = 0, None
            return False
        self.silent_ms += FRAME_MS
        if self.check is not None and self._job is None and self.silent_ms >= self.early_ms:
            self._start(frames)
        if self.silent_ms < self.end_ms:
            return False
        job = self._job
        if self.silent_ms >= self.more_ms:
            self.cut = job["n"] if job else None
            return True
        if job is None:
            return True
        if not job["done"].is_set():
            return False                     # still transcribing: keep listening (up to wait_more)
        if job["error"] is None and self.unfinished(job["result"]):
            self.extended = True
            return False
        self.cut = job["n"]
        return True

    def _start(self, frames: list[bytes]) -> None:
        job = {"n": len(frames), "done": threading.Event(), "result": None, "error": None}
        audio = Recorder._to_float(frames)

        def run():
            try:
                job["result"] = self.check(audio)
            except Exception as exc:          # the normal transcription afterwards will report it
                job["error"] = exc
            finally:
                job["done"].set()
        self._job = job
        if self.background:
            threading.Thread(target=run, name="stt-early", daemon=True).start()
        else:
            run()

    def reuse(self, audio: np.ndarray | None, timeout: float = 30.0):
        """The early transcript, if it was made from exactly this audio (else None)."""
        job = self._job
        if audio is None or job is None or job["n"] * FRAME != len(audio):
            return None
        if not job["done"].wait(timeout) or job["error"] is not None:
            return None
        return job["result"]


class Recorder:
    def __init__(self, device: str | None = None, on_level: Callable[[float], None] | None = None,
                 sensitivity: float | None = None):
        self.device = device
        self.on_level = on_level or (lambda level: None)
        self.min_rms, self.speech_prob, self.silence_prob = gate(sensitivity)

    @staticmethod
    def warm_up() -> None:
        """Load the speech detector ahead of time (its import takes ~1.5 s) so the first
        press of the hotkey starts listening at once. Safe to call from any thread."""
        try:
            silero_vad()
        except Exception:
            pass   # reported properly when listening actually starts

    def record_utterance(self, start_timeout: float = 6.0, end_silence: float = 0.9, max_seconds: float = 30.0,
                         cancel: threading.Event | None = None,
                         on_speech_start: Callable[[], None] | None = None,
                         endpointer: Endpointer | None = None, trace=None) -> np.ndarray | None:
        """Block until one utterance is captured. Returns float32 mono 16 kHz audio, or None if
        nobody spoke before start_timeout or it was cancelled."""
        import sounddevice as sd

        ep = endpointer or Endpointer(end_silence)

        vad = silero_vad()
        cancel = cancel or threading.Event()
        dev = _find_device(self.device)
        frames: list[bytes] = []
        preroll: collections.deque[bytes] = collections.deque(maxlen=10)   # 300 ms before speech starts
        recent: collections.deque[bool] = collections.deque(maxlen=8)
        pending = np.zeros(0, dtype=np.int16)

        try:
            stream, rate = self._open(dev)
            resample = _Resampler(rate)
            with stream:
                started = False
                last_voiced = 0.0
                if trace:
                    trace.mark("mic_open")
                t0 = time.monotonic()
                while not cancel.is_set():
                    data, _overflow = stream.read(stream.blocksize)
                    pending = np.concatenate([pending, resample(np.frombuffer(bytes(data), dtype=np.int16))])
                    while len(pending) >= FRAME:
                        frame, pending = pending[:FRAME], pending[FRAME:]
                        raw = frame.tobytes()
                        rms = float(np.sqrt(np.mean((frame.astype(np.float32) / 32768) ** 2)))
                        self.on_level(min(1.0, rms * 8))
                        prob = float(vad.predict(frame)) if rms >= self.min_rms else 0.0
                        voiced = prob >= (self.silence_prob if started else self.speech_prob)
                        recent.append(voiced)
                        if voiced and trace:
                            last_voiced = trace.now()
                        if not started:
                            preroll.append(raw)
                            if sum(recent) >= 4:          # ~120 ms of speech in the last 240 ms
                                started = True
                                if trace:
                                    trace.mark("speech_start")
                                frames.extend(preroll)
                                if on_speech_start:
                                    on_speech_start()
                            elif time.monotonic() - t0 > start_timeout:
                                return None
                            continue
                        frames.append(raw)
                        if ep.step(voiced, frames) or len(frames) * FRAME_MS >= max_seconds * 1000:
                            if trace:
                                trace.mark("speech_end", last_voiced)
                            return self._to_float(frames[: ep.cut] if ep.cut else frames)
                return None
        except sd.PortAudioError as exc:
            raise MicError(f"Microphone problem: {exc}") from exc
        finally:
            self.on_level(0.0)

    def _open(self, dev):
        """The mic at 16 kHz if the driver allows it, else at its own rate."""
        import sounddevice as sd
        try:
            return sd.RawInputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16", blocksize=FRAME,
                                     device=dev), SAMPLE_RATE
        except Exception:
            rate = int(sd.query_devices(dev, "input")["default_samplerate"])
            return sd.RawInputStream(samplerate=rate, channels=1, dtype="int16",
                                     blocksize=int(rate * FRAME_MS / 1000), device=dev), rate

    @staticmethod
    def _to_float(frames: list[bytes]) -> np.ndarray:
        return np.frombuffer(b"".join(frames), dtype=np.int16).astype(np.float32) / 32768.0
