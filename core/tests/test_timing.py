"""Timing logs: the numbers are right, and nothing you said is written down."""

import json

import numpy as np

from companion import timing
from companion.app import Companion
from companion.dev.bench import WavStream, trim
from companion.settings import Settings
from companion.settings.paths import logs_dir

from fakes import FakePlatform


class Clock:
    def __init__(self):
        self.t = 10.0

    def __call__(self):
        return self.t


def test_marks_count_from_the_start_and_the_first_one_wins():
    clock = Clock()
    tr = timing.Trace("hotkey", clock)
    clock.t += 1.0
    tr.mark("speech_end")
    clock.t += 1.2
    tr.mark("transcript")
    clock.t += 0.01
    tr.mark("action_start")
    tr.mark("action_sent")
    clock.t += 0.5
    tr.mark("action_sent")
    tr.mark("done")
    assert tr.marks["speech_end"] == 1000 and tr.marks["action_sent"] == 2210
    assert tr.summary() == {"to_transcript": 1200, "to_action": 1210, "to_done": 1710}


def test_typed_commands_count_from_when_they_were_sent():
    clock = Clock()
    tr = timing.Trace("text", clock)
    clock.t += 0.02
    tr.mark("action_start")
    assert tr.summary() == {"to_action": 20}


def test_sent_marks_only_the_command_being_run():
    timing.activate(None)
    timing.sent()                      # nothing running: no error
    tr = timing.Trace()
    timing.activate(tr)
    timing.sent()
    timing.activate(None)
    assert "action_sent" in tr.marks


def test_each_command_is_logged_without_its_words(tmp_path):
    c = Companion(Settings(), FakePlatform(tmp_path))
    c.load_apps()
    c.handle("type my secret plan")
    c.handle("gibberish nobody understands")
    files = list(logs_dir().glob("timing-*.jsonl"))
    text = files[0].read_text(encoding="utf-8")
    lines = [json.loads(line) for line in text.splitlines()]
    assert [e["intent"] for e in lines] == ["input", None]
    assert "done" in lines[0]["ms"] and "secret" not in text and "gibberish" not in text


def test_the_bench_microphone_plays_in_real_time_then_silence():
    clock = Clock()

    def sleep(s):
        clock.t += s
    with WavStream(np.ones(700, np.int16), 480, clock, sleep) as mic:
        first, _ = mic.read(480)
        second, _ = mic.read(480)
    assert np.frombuffer(first, np.int16).sum() == 480 and np.frombuffer(second, np.int16).sum() == 220
    assert abs(clock.t - 10.0 - 960 / 16000) < 1e-6


def test_trim_drops_the_quiet_ends():
    x = np.concatenate([np.zeros(100, np.int16), np.full(50, 5000, np.int16), np.zeros(70, np.int16)])
    assert len(trim(x)) == 50
