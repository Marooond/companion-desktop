"""Speech-to-text with faster-whisper. Loaded on demand, unloaded after the performance mode's idle time."""

from __future__ import annotations

import math
import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..settings import Settings

# seconds before an unused model is unloaded (None = keep loaded) — SPEC Part F
IDLE_UNLOAD = {"eco": 300, "balanced": 1800, "max": None}

# Whisper's classic inventions on silence/noise
HALLUCINATIONS = {
    "thank you", "thank you.", "thanks for watching", "thanks for watching!", "you", "bye", "bye.",
    "thank you for watching", "subtitles by the amara.org community", ".", "",
}

PROMPT = ("Commands for a desktop assistant: open Spotify and play lofi, then snap it to the left. "
          "Open VS Code, Chrome, Discord, YouTube; volume 30; minimise this, maximise it; "
          "put it on my other screen; press control shift T; type hello; screenshot.")
MAX_HINT_NAMES = 30


def stt_prompt(names: list[str]) -> str:
    """Names to expect, then the base prompt, so 'Veritasium' or 'Obsidian' come out spelt right.
    Names go first: words at the end of a prompt can leak into the start of the transcript
    (a list labelled 'Names:' turned 'Minimise Discord' into 'Names, Discord')."""
    seen, keep = set(), []
    for n in names:
        n = " ".join(str(n or "").split())[:40]
        if n and n.lower() not in seen:
            seen.add(n.lower())
            keep.append(n)
    return (", ".join(keep[:MAX_HINT_NAMES]) + ". " if keep else "") + PROMPT


@dataclass
class Transcript:
    text: str
    confidence: float          # 0..1
    seconds: float             # how long transcription took


# model plan per performance mode: (fast first pass, accurate second pass or None)
PLANS = {"eco": ("base.en", None), "balanced": ("base.en", "small.en"), "max": ("small.en", None)}
RETRY_BELOW = 0.8     # first-pass confidence under this gets a second, more accurate pass
# with an NVIDIA GPU and its CUDA libraries: the most accurate model, fast enough for one pass
GPU_MODEL = "large-v3-turbo"
GPU_MODES = ("balanced", "max")      # eco stays on the CPU: the GPU costs battery

_cuda: bool | None = None


def _nvidia_dll_dirs() -> list[str]:
    """The DLL folders of NVIDIA's pip packages (nvidia-cublas-cu12, nvidia-cudnn-cu12), if installed."""
    out = []
    for base in sys.path:
        root = Path(base) / "nvidia"
        if root.is_dir():
            out += [str(b) for b in root.glob("*/bin") if b.is_dir()]
    return out


def cuda_ready() -> bool:
    """True if speech recognition can run on the GPU here. Checked once."""
    global _cuda
    if _cuda is not None:
        return _cuda
    _cuda = False
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() < 1:
            return False
        if os.name == "nt":
            import ctypes
            for d in _nvidia_dll_dirs():
                os.add_dll_directory(d)
                os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
            for dll in ("cublas64_12.dll", "cudnn64_9.dll"):
                ctypes.WinDLL(dll)
        _cuda = True
    except Exception:
        _cuda = False
    return _cuda


class Transcriber:
    """Two-pass: a fast model for the usual case, a stronger one only when the fast one is unsure."""

    def __init__(self, settings: Settings, models_dir: Path):
        self.settings = settings
        self.models_dir = models_dir / "whisper"
        self._models: dict[str, object] = {}
        self._lock = threading.Lock()                       # guards the two dicts
        self._load_locks: dict[str, threading.Lock] = {}     # one per model, so loading one never blocks the other
        self._last_used = 0.0
        self._watchdog: threading.Thread | None = None
        self._gpu_failed = False

    def plan(self) -> tuple[str, str | None]:
        chosen = self.settings.get("voice.stt_model") or "auto"
        if chosen != "auto":
            return chosen, None
        mode = self.settings.get("performance.mode") or "balanced"
        if mode in GPU_MODES and not self._gpu_failed and cuda_ready():
            return GPU_MODEL, None
        return PLANS.get(mode, PLANS["balanced"])

    @property
    def device(self) -> str:
        return "cuda" if self.plan()[0] == GPU_MODEL and cuda_ready() and not self._gpu_failed else "cpu"

    @property
    def loaded(self) -> bool:
        return self.plan()[0] in self._models

    def _get(self, name: str):
        with self._lock:
            load_lock = self._load_locks.setdefault(name, threading.Lock())
        with load_lock:
            model = self._models.get(name)
            if model is None:
                from faster_whisper import WhisperModel
                self.models_dir.mkdir(parents=True, exist_ok=True)
                model = None
                if name == GPU_MODEL and cuda_ready() and not self._gpu_failed:
                    try:
                        model = WhisperModel(name, device="cuda", compute_type="float16",
                                             download_root=str(self.models_dir))
                    except Exception:
                        self._gpu_failed = True     # fall back to the CPU models from now on
                        name = self.plan()[0]
                        model = self._models.get(name)
                if model is None:
                    model = WhisperModel(name, device="cpu", compute_type="int8",
                                         download_root=str(self.models_dir), cpu_threads=8)
                with self._lock:
                    self._models[name] = model
        self._last_used = time.monotonic()
        self._start_watchdog()
        return model

    def ensure_loaded(self) -> None:
        self._get(self.plan()[0])

    def preload_async(self, both: bool = False) -> None:
        fast, accurate = self.plan()
        if fast in self._models and (not both or not accurate or accurate in self._models):
            return

        def load():
            try:
                self._get(fast)
                if both and accurate:
                    self._get(accurate)
            except Exception:
                pass  # the real transcribe call will surface the error
        threading.Thread(target=load, name="stt-preload", daemon=True).start()

    def unload(self) -> None:
        with self._lock:
            self._models.clear()

    def _keep_loaded(self) -> bool:
        return bool(self.settings.get("performance.keep_stt_loaded")) or \
            IDLE_UNLOAD.get(self.settings.get("performance.mode") or "balanced") is None

    def _start_watchdog(self) -> None:
        if self._watchdog and self._watchdog.is_alive():
            return

        def watch():
            while self._models:
                time.sleep(15)
                limit = IDLE_UNLOAD.get(self.settings.get("performance.mode") or "balanced")
                if self._keep_loaded() or limit is None:
                    continue
                if time.monotonic() - self._last_used > limit:
                    self.unload()
        self._watchdog = threading.Thread(target=watch, name="stt-idle", daemon=True)
        self._watchdog.start()

    def _run(self, name: str, audio: np.ndarray, hint: str) -> Transcript:
        t0 = time.monotonic()
        model = self._get(name)
        segments, _info = model.transcribe(
            audio, language="en", beam_size=5, vad_filter=False, without_timestamps=True,
            condition_on_previous_text=False, initial_prompt=(hint or PROMPT))
        segs = list(segments)
        text = " ".join(s.text.strip() for s in segs).strip()
        if not segs or not text:
            return Transcript("", 0.0, time.monotonic() - t0)
        total = sum(max(1, len(s.text)) for s in segs)
        conf = sum(math.exp(s.avg_logprob) * (1 - s.no_speech_prob) * max(1, len(s.text)) for s in segs) / total
        if text.lower().strip(" .!?") in {h.strip(" .!?") for h in HALLUCINATIONS} and conf < 0.75:
            return Transcript("", conf, time.monotonic() - t0)
        return Transcript(text, round(min(1.0, conf), 3), time.monotonic() - t0)

    def transcribe(self, audio: np.ndarray, hint: str = "") -> Transcript:
        fast, accurate = self.plan()
        try:
            first = self._run(fast, audio, hint)
        except Exception:
            if fast != GPU_MODEL or self._gpu_failed:
                raise
            # a GPU library missing or out of memory: carry on with the CPU models, this time and after
            self._gpu_failed = True
            with self._lock:
                self._models.pop(GPU_MODEL, None)
            return self.transcribe(audio, hint)
        if accurate is None or first.confidence >= RETRY_BELOW:
            return first
        second = self._run(accurate, audio, hint)
        best = second if second.confidence >= first.confidence else first
        return Transcript(best.text, best.confidence, first.seconds + second.seconds)
