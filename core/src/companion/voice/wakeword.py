"""Optional always-on wake word (openWakeWord, CPU). Off until the user picks or trains a phrase.

Only this runs continuously while idle (SPEC Part F); it pauses while a command is being recorded.
"""

from __future__ import annotations

import threading
import time
from typing import Callable

import numpy as np

PRETRAINED = {"hey_mycroft": "hey mycroft", "hey_jarvis": "hey jarvis", "hey_rhasspy": "hey rhasspy",
              "alexa": "alexa"}
CHUNK = 1280  # 80 ms at 16 kHz, what openWakeWord expects


class WakeWordListener:
    def __init__(self, model_name: str, on_wake: Callable[[], None], device: str | None = None,
                 threshold: float = 0.5):
        self.model_name = model_name
        self.on_wake = on_wake
        self.device = device
        self.threshold = threshold
        self._paused = threading.Event()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="wakeword", daemon=True)
        self.error: str | None = None

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    def _load(self):
        from openwakeword.model import Model
        from openwakeword.utils import download_models
        if self.model_name in PRETRAINED:
            download_models(model_names=[self.model_name])   # once; cached with the library
        # a pretrained name, or the path to a custom-trained .onnx
        return Model(wakeword_models=[self.model_name], inference_framework="onnx")

    def _run(self) -> None:
        import sounddevice as sd

        from .audio import _find_device, _Resampler
        try:
            model = self._load()
        except Exception as exc:
            self.error = f"Couldn't load the wake word model: {exc}"
            return
        while not self._stop.is_set():
            if self._paused.is_set():
                time.sleep(0.1)
                continue
            try:
                dev = _find_device(self.device)
                rate = int(sd.query_devices(dev, "input")["default_samplerate"])
                resample = _Resampler(rate)
                block = int(rate * 0.08)
                with sd.RawInputStream(samplerate=rate, channels=1, dtype="int16", blocksize=block, device=dev) as s:
                    pending = np.zeros(0, dtype=np.int16)
                    while not self._stop.is_set() and not self._paused.is_set():
                        data, _ = s.read(block)
                        pending = np.concatenate([pending, resample(np.frombuffer(bytes(data), dtype=np.int16))])
                        while len(pending) >= CHUNK:
                            chunk, pending = pending[:CHUNK], pending[CHUNK:]
                            scores = model.predict(chunk)
                            if max(scores.values(), default=0) >= self.threshold:
                                model.reset()
                                self.on_wake()
                                time.sleep(1.0)
                                pending = np.zeros(0, dtype=np.int16)
            except Exception as exc:  # mic unplugged etc: wait and retry
                self.error = str(exc)
                time.sleep(2)
