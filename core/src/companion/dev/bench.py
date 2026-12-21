"""`companion bench`: play recordings through the real voice pipeline in real time and report where the
time goes. The microphone, speech detector, speech recognition, router and executor code are the real
ones; the PC underneath is the tests' in-memory one, so nothing opens, moves or makes a sound.

Your settings are read, never changed, and no recording or transcript is written to disk.
"""

from __future__ import annotations

import os
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[4]
PHRASES = ("open spotify", "volume thirty", "open spotify on my second monitor", "snap this to the left",
           "open notepad and snap it to the left")
LEAD_S = 0.4            # quiet before each recording, as after pressing the shortcut


def synthesise(folder: Path) -> list[Path]:
    """Phrases in Windows' built-in voice, for a baseline without recordings of you."""
    lines = ["Add-Type -AssemblyName System.Speech",
             "$f=New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000,"
             "[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,"
             "[System.Speech.AudioFormat.AudioChannel]::Mono)"]
    out = []
    for i, phrase in enumerate(PHRASES):
        path = folder / f"{i}-{phrase.replace(' ', '-')}.wav"
        quoted = str(path).replace("'", "''")
        lines.append(f"$v=New-Object System.Speech.Synthesis.SpeechSynthesizer;$v.SetOutputToWaveFile('{quoted}',$f);"
                     f"$v.Speak('{phrase}');$v.Dispose()")
        out.append(path)
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "\n".join(lines)], check=True,
                   timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
    return out


def load_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1:
            raise ValueError(f"{path.name}: needs to be 16-bit mono")
        rate, data = w.getframerate(), np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    if rate != 16000:
        from ..voice.audio import _Resampler
        data = _Resampler(rate)(data)
    return trim(data)


def trim(data: np.ndarray, floor: int = 300) -> np.ndarray:
    """Without the quiet at either end, so the end of the recording is the end of the speech."""
    loud = np.flatnonzero(np.abs(data.astype(np.int32)) > floor)
    return data[loud[0]: loud[-1] + 1] if len(loud) else data


class WavStream:
    """A microphone that hears `signal`, then silence, no faster than real time."""

    def __init__(self, signal: np.ndarray, blocksize: int, clock=time.perf_counter, sleep=time.sleep):
        self.signal, self.blocksize, self.pos = signal, blocksize, 0
        self.clock, self.sleep = clock, sleep

    def __enter__(self):
        self.t0 = self.clock()
        return self

    def __exit__(self, *exc):
        return None

    def read(self, n: int):
        chunk = self.signal[self.pos: self.pos + n]
        self.pos += n
        wait = self.t0 + self.pos / 16000 - self.clock()
        if wait > 0:
            self.sleep(wait)
        return np.concatenate([chunk, np.zeros(n - len(chunk), np.int16)]).tobytes(), False


def _pipeline(home: Path):
    """The real pipeline over the in-memory PC, with your settings and models."""
    from ..settings import Settings, app_data_dir
    real_home = app_data_dir()
    mine = Settings().data
    os.environ["COMPANION_HOME"] = str(home)       # logs and settings changes go to a temporary folder
    settings = Settings()
    settings.data = mine

    tests = REPO / "core" / "tests"
    if str(tests) not in sys.path:
        sys.path.insert(0, str(tests))
    from fakes import FakePlatform

    from ..app import Companion, Worker
    from ..voice.audio import FRAME, SAMPLE_RATE, Recorder
    from ..voice.controller import VoiceController

    companion = Companion(settings, FakePlatform(home))
    companion.load_apps()

    class Silent:
        speaking = False

        def __getattr__(self, name):
            return lambda *a, **k: None

    class WavRecorder(Recorder):
        signal = np.zeros(0, np.int16)

        def _open(self, dev):
            return WavStream(WavRecorder.signal, FRAME), SAMPLE_RATE

    results: list[tuple] = []
    arrived = threading.Event()

    def on_result(kind, data):
        if kind in ("result", "error"):
            results.append((kind, data))
            arrived.set()
    worker = Worker(companion, on_result)
    worker.start()
    voice = VoiceController(companion, lambda text, meta: worker.submit("command", (text, False, meta)))
    voice.stt.models_dir = real_home / "models" / "whisper"
    voice.tts = Silent()
    voice.recorder_cls = WavRecorder
    voice.say = lambda text, **kw: (results.append(("said", text)), arrived.set())
    Recorder.warm_up()
    return voice, WavRecorder, results, arrived


def run_one(voice, recorder, results, arrived, signal):
    from ..timing import Trace
    results.clear()
    arrived.clear()
    recorder.signal = np.concatenate([np.zeros(int(LEAD_S * 16000), np.int16), signal])
    trace = Trace("bench")
    voice._start_listening(follow_up=False, trace=trace)
    if not arrived.wait(60):
        return trace, None
    with voice._busy:                      # the listening thread has finished with the microphone
        pass
    voice.state = "idle"
    return trace, results[0]


def main(folder: str | None = None, repeat: int = 5) -> int:
    with tempfile.TemporaryDirectory(prefix="companion-bench-") as tmp:
        home = Path(tmp)
        wavs = sorted(Path(folder).glob("*.wav")) if folder else synthesise(home)
        if not wavs:
            print(f"No WAV files in {folder}.")
            return 1
        signals = [(p.stem, load_wav(p)) for p in wavs]
        voice, recorder, results, arrived = _pipeline(home)
        print(f"Speech model: {voice.stt.plan()[0]} on {voice.stt.device}. "
              f"Silence wait: {voice.settings.get('voice.end_silence_ms')} ms. "
              f"{'Your recordings' if folder else 'Synthetic voice'}, {len(signals)} phrases x {repeat}.\n")
        cold, got = run_one(voice, recorder, results, arrived, signals[0][1])
        print(f"First command, model not loaded: action {cold.summary().get('to_action', '?')} ms after speech\n")
        print(f"{'phrase':44}{'words known':>12}{'action':>9}{'done':>9}   understood as")
        every: list[float] = []
        for name, signal in signals:
            rows, last = [], None
            for _ in range(repeat):
                trace, last = run_one(voice, recorder, results, arrived, signal)
                rows.append(trace.summary())
            mid = {k: statistics.median(r[k] for r in rows if k in r) if any(k in r for r in rows) else float("nan")
                   for k in ("to_transcript", "to_action", "to_done")}
            every += [r["to_action"] for r in rows if "to_action" in r]
            intent = "nothing"
            if last and last[0] == "result":
                intent = last[1][0].intent if last[1][0].is_action else "not understood"
            elif last:
                intent = f"{last[0]}: {last[1]}"
            print(f"{name[:43]:44}{mid['to_transcript']:>9.0f} ms{mid['to_action']:>6.0f} ms{mid['to_done']:>6.0f} ms"
                  f"   {intent}")
        if every:
            every.sort()
            p95 = every[min(len(every) - 1, int(len(every) * 0.95))]
            print(f"\nEnd of speech to action: median {statistics.median(every):.0f} ms, "
                  f"95th percentile {p95:.0f} ms ({len(every)} commands)")
        sys.stdout.flush()
        voice.stt.unload()
    return 0
