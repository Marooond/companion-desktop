"""Speech-to-text with faster-whisper. Loaded on demand, unloaded after the performance mode's idle time."""

from __future__ import annotations

import math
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

PROMPT = ("Commands for a desktop assistant: open Spotify, YouTube, VS Code, Chrome, Discord; "
          "volume 30; snap left; minimise this; screenshot.")


@dataclass
class Transcript:
    text: str
    confidence: float          # 0..1
    seconds: float             # how long transcription took


# model plan per performance mode: (fast first pass, accurate second pass or None)
PLANS = {"eco": ("base.en", None), "balanced": ("base.en", "small.en"), "max": ("small.en", None)}
RETRY_BELOW = 0.8     # first-pass confidence under this gets a second, more accurate pass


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

    def plan(self) -> tuple[str, str | None]:
        chosen = self.settings.get("voice.stt_model") or "auto"
        if chosen != "auto":
            return chosen, None
        return PLANS.get(self.settings.get("performance.mode") or "balanced", PLANS["balanced"])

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
        first = self._run(fast, audio, hint)
        if accurate is None or first.confidence >= RETRY_BELOW:
            return first
        second = self._run(accurate, audio, hint)
        best = second if second.confidence >= first.confidence else first
        return Transcript(best.text, best.confidence, first.seconds + second.seconds)
