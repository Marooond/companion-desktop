"""Voice behaviour without a microphone: decisions, text clean-up, and a full turn with fakes."""

import threading
import time

import numpy as np
import pytest

from companion.conversation import Conversation
from companion.voice import controller as vc
from companion.voice.hotkey import HotkeyError, parse_combo
from companion.voice.stt import Transcript
from companion.voice.tts import speakable


# ---------------------------------------------------------------- read-back & follow-up rules
@pytest.mark.parametrize("said,conf,expected", [
    ("open spotify", 0.4, False),          # just-do-it: run it even if unsure
    ("volume 30", 0.4, False),
    ("close chrome", 0.4, True),           # beyond just-do-it and unsure: read back
    ("type hello", 0.5, True),
    ("close chrome", 0.9, False),          # sure enough
    ("wifi off", 0.5, True),
    ("open spotify and close chrome", 0.5, True),
    ("what's the weather", 0.3, False),    # goes to Claude, which has its own speech-care rule
])
def test_needs_readback(router, said, conf, expected):
    assert vc.needs_readback(router.route(said), conf, 0.6) is expected


@pytest.mark.parametrize("said,expected", [
    ("play lofi on youtube", False), ("play", False), ("next song", False), ("wifi off", False),
    ("volume 30", True), ("open spotify", True), ("what's the time", True),
])
def test_follow_up_window(router, said, expected):
    assert vc.follow_up_allowed(router.route(said)) is expected


@pytest.mark.parametrize("said,yes,no", [
    ("yes", True, False), ("Yeah.", True, False), ("go ahead", True, False), ("no", False, True),
    ("nope", False, True), ("never mind", False, True), ("open spotify", False, False),
])
def test_yes_no(said, yes, no):
    assert bool(vc.YES.match(said)) is yes and bool(vc.NO.match(said)) is no


# ---------------------------------------------------------------- text, hotkeys, memory
def test_speakable_strips_urls_code_and_markdown():
    out = speakable("**Done.** See https://example.com/x and `C:\\Users\\x\\file.txt`")
    assert "http" not in out and "*" not in out and "C:" not in out


def test_speakable_trims_long_text():
    assert len(speakable("This is a sentence. " * 50)) <= 245


@pytest.mark.parametrize("combo,expected", [
    ("Ctrl+Space", (0x2, 0x20)), ("ctrl+alt+j", (0x3, ord("J"))), ("F9", (0, 0x78)), ("Win+Shift+A", (0xC, 0x41)),
])
def test_parse_combo(combo, expected):
    assert parse_combo(combo) == expected


def test_parse_combo_rejects_nonsense():
    with pytest.raises(HotkeyError):
        parse_combo("Ctrl+Banana")
    with pytest.raises(HotkeyError):
        parse_combo("Ctrl+Shift")


def test_conversation_keeps_recent_turns_and_redacts():
    conv = Conversation(max_turns=3)
    conv.add_user("email me at someone@example.com", None, "voice")
    conv.add_assistant("I can't do that one yet.", "needs_claude")
    conv.add_user("open spotify", "open_app")
    conv.add_assistant("Opened Spotify.", "done")
    ctx = conv.as_context()
    assert "someone@example.com" not in ctx
    assert ctx.splitlines()[-1] == "You: Opened Spotify. [done]"
    assert len(conv.recent()) == 3


def test_conversation_expires():
    conv = Conversation(expire_seconds=0.01)
    conv.add_user("hi")
    time.sleep(0.05)
    assert conv.recent() == []


# ---------------------------------------------------------------- router: loose speech
@pytest.mark.parametrize("said,intent,slots", [
    ("open youtube no spotify", "open_app", {"app": "Spotify"}),
    ("close discord actually close chrome", "close", {"app": "Google Chrome"}),
    ("volume 30 no 40", "media", {"level": 40}),
    ("open chrome sorry i mean spotify", "open_app", {"app": "Spotify"}),
    ("actually make it louder", "media", {"action": "volume_step"}),
    ("um open spotify", "open_app", {"app": "Spotify"}),
    ("play no scrubs on spotify", "play_spotify", {"query": "no scrubs"}),   # "no" inside a title
])
def test_self_corrections(router, said, intent, slots):
    r = router.route(said)
    assert r.is_action and r.intent == intent, (said, r)
    for k, v in slots.items():
        assert r.slots.get(k) == v


@pytest.mark.parametrize("said,reply", [
    ("never mind", "Okay."), ("thanks", "Any time."), ("thank you so much", "Any time."),
    ("hello", "Hi. What can I do?"), ("perfect", "Glad that worked."),
])
def test_small_talk(router, said, reply):
    r = router.route(said)
    assert r.intent == "dismiss" and r.slots["reply"] == reply


def test_cancel_that_is_still_undo(router):
    assert router.route("cancel that").intent == "undo"


# ---------------------------------------------------------------- a full voice turn, with fakes
class FakeRecorder:
    queue: list = []

    def __init__(self, *a, **k):
        pass

    @staticmethod
    def warm_up():
        pass

    def record_utterance(self, **kw):
        return FakeRecorder.queue.pop(0) if FakeRecorder.queue else None


class FakeSTT:
    script: list = []

    def __init__(self, *a, **k):
        self.loaded = True

    def preload_async(self, *a, **k):
        pass

    def transcribe(self, audio, hint=""):
        return FakeSTT.script.pop(0)


class FakeTTS:
    def __init__(self, *a, **k):
        self.said = []
        self.speaking = False

    def speak(self, text):
        self.said.append(text)

    def stop(self):
        pass

    def wait(self, timeout=0):
        return True

    def preload_async(self):
        pass


@pytest.fixture
def voice(monkeypatch, router, isolated_app_data):
    from companion.settings import Settings
    monkeypatch.setattr(vc, "Recorder", FakeRecorder)
    monkeypatch.setattr(vc, "Transcriber", FakeSTT)
    monkeypatch.setattr(vc, "Speaker", FakeTTS)
    monkeypatch.setattr(vc.VoiceController, "_media_playing", staticmethod(lambda: False))

    class C:
        settings = Settings()
        route = staticmethod(router.route)
    submitted = []
    ctl = vc.VoiceController(C(), lambda text, meta: submitted.append(
        (text, {k: v for k, v in meta.items() if k != "trace"})))
    ctl.submitted = submitted
    return ctl


def _turn(ctl, follow_up=False):
    ctl._busy.acquire()
    try:
        ctl._listen(follow_up)
    finally:
        ctl._busy.release()


def test_confident_command_is_submitted(voice):
    FakeRecorder.queue = [np.zeros(10)]
    FakeSTT.script = [Transcript("Open Spotify.", 0.95, 0.3)]
    _turn(voice)
    assert voice.submitted == [("Open Spotify.", {"input_mode": "voice", "stt_confidence": 0.95})]


def test_unsure_risky_command_is_read_back_then_confirmed(voice):
    FakeRecorder.queue = [np.zeros(10), np.zeros(10)]
    FakeSTT.script = [Transcript("close chrome", 0.5, 0.3), Transcript("yes", 0.9, 0.2)]
    _turn(voice)
    assert voice.tts.said == ["Did you say: close chrome?"] and voice.submitted == []
    _turn(voice, follow_up=True)
    assert voice.submitted[0][0] == "close chrome" and voice.submitted[0][1]["confirmed"]


def test_read_back_declined(voice):
    FakeRecorder.queue = [np.zeros(10), np.zeros(10)]
    FakeSTT.script = [Transcript("close chrome", 0.5, 0.3), Transcript("no", 0.9, 0.2)]
    _turn(voice)
    _turn(voice, follow_up=True)
    assert voice.submitted == [] and voice.tts.said[-1] == "Okay, I won't."


def test_mumble_asks_again_but_follow_up_noise_is_ignored(voice):
    FakeRecorder.queue = [np.zeros(10), np.zeros(10)]
    FakeSTT.script = [Transcript("", 0.0, 0.2), Transcript("mm", 0.1, 0.2)]
    _turn(voice)
    assert voice.tts.said == ["Sorry, I didn't catch that."]
    _turn(voice, follow_up=True)
    assert voice.tts.said == ["Sorry, I didn't catch that."] and voice.submitted == []


def test_silence_does_nothing(voice):
    FakeRecorder.queue = []
    _turn(voice)
    assert voice.submitted == [] and voice.state == "idle"


def test_reply_spoken_only_for_voice(voice, router):
    from companion.executor.outcome import done
    voice.on_outcome(router.route("volume 30"), done("Volume 30."), {"input_mode": "text"})
    assert voice.tts.said == []
    voice.on_outcome(router.route("volume 30"), done("Volume 30."), {"input_mode": "voice"})
    assert voice.tts.said == ["Volume 30."]


# ---- recorder start/end-of-speech logic, with a fake mic and a fake speech detector ----

class _FakeVAD:
    def predict(self, frame):
        return 0.9 if np.abs(frame).mean() > 2000 else 0.05


def _fake_mic(signal):
    class Stream:
        def __init__(self, samplerate, channels, dtype, blocksize, device):
            self.blocksize, self.pos = blocksize, 0

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def read(self, n):
            chunk = signal[self.pos:self.pos + n]
            self.pos += n
            if len(chunk) < n:
                chunk = np.concatenate([chunk, np.zeros(n - len(chunk), dtype=np.int16)])
            return chunk.tobytes(), False
    return Stream


@pytest.fixture
def fake_audio(monkeypatch):
    import sounddevice as sd

    from companion.voice import audio
    monkeypatch.setattr(audio, "silero_vad", lambda: _FakeVAD())

    def use(signal):
        monkeypatch.setattr(sd, "RawInputStream", _fake_mic(signal))
    return audio, use


def test_recorder_captures_one_utterance_with_preroll_and_tail(fake_audio):
    audio, use = fake_audio
    sr = audio.SAMPLE_RATE
    t = np.arange(sr) / sr
    speech = (8000 * np.sin(2 * np.pi * 220 * t)).astype(np.int16)                 # 1 s "speech"
    use(np.concatenate([np.zeros(sr // 2, np.int16), speech, np.zeros(3 * sr, np.int16)]))
    started = []
    out = audio.Recorder().record_utterance(start_timeout=5, end_silence=0.8,
                                            on_speech_start=lambda: started.append(1))
    assert started == [1]
    assert out.dtype == np.float32
    assert 1.6 <= len(out) / sr <= 2.2          # speech + up to 300 ms preroll + 800 ms tail


def test_recorder_returns_none_when_nobody_speaks(fake_audio):
    audio, use = fake_audio
    use(np.zeros(audio.SAMPLE_RATE * 60, np.int16))
    assert audio.Recorder().record_utterance(start_timeout=0.05) is None


def test_recorder_stops_at_max_length(fake_audio):
    audio, use = fake_audio
    sr = audio.SAMPLE_RATE
    t = np.arange(sr * 10) / sr
    use((8000 * np.sin(2 * np.pi * 220 * t)).astype(np.int16))
    out = audio.Recorder().record_utterance(start_timeout=5, max_seconds=2)
    assert 1.9 <= len(out) / sr <= 2.4


def test_recorder_honours_cancel(fake_audio):
    import threading
    audio, use = fake_audio
    use(np.zeros(audio.SAMPLE_RATE * 60, np.int16))
    cancel = threading.Event()
    cancel.set()
    assert audio.Recorder().record_utterance(start_timeout=5, cancel=cancel) is None


def test_speaker_unloads_voice_only_when_idle(isolated_app_data):
    from companion.settings import Settings
    from companion.voice.tts import Speaker
    sp = Speaker(Settings(), isolated_app_data)
    sp._voice = object()
    sp._speaking.set()
    sp.unload()
    assert sp.loaded                      # never pulled out from under a sentence being spoken
    sp._speaking.clear()
    sp.unload()
    assert not sp.loaded


def test_silero_wrapper_finds_model_without_importing_openwakeword(monkeypatch):
    import os
    import sys

    from companion.voice.audio import _silero_path
    monkeypatch.setattr(os.path, "exists", lambda p: True)      # no download in tests
    for name in [m for m in sys.modules if m.split(".")[0] == "openwakeword"]:
        monkeypatch.delitem(sys.modules, name)
    assert _silero_path().endswith("silero_vad.onnx")
    assert "openwakeword" not in sys.modules


# ---------------------------------------------------------------- knowing when you've finished
@pytest.mark.parametrize("text, more", [
    ("Open Spotify and", True), ("Open Spotify and.", True), ("snap it to the", True), ("open spotify,", True),
    ("Open Spotify and then", True), ("um", True), ("search for", True),
    ("Open Spotify.", False), ("turn it on", False), ("zoom in", False), ("snap this", False), ("", False),
])
def test_sounds_unfinished(text, more):
    from companion.voice.audio import sounds_unfinished
    assert sounds_unfinished(text) is more


def _speech(sr, seconds):
    t = np.arange(int(sr * seconds)) / sr
    return (8000 * np.sin(2 * np.pi * 220 * t)).astype(np.int16)


def test_recorder_waits_when_it_sounds_unfinished_and_keeps_both_halves(fake_audio):
    audio, use = fake_audio
    sr = audio.SAMPLE_RATE
    gap = np.zeros(int(sr * 1.8), np.int16)          # longer than the normal 1.2 s pause
    use(np.concatenate([np.zeros(sr // 2, np.int16), _speech(sr, 1), gap, _speech(sr, 1),
                        np.zeros(5 * sr, np.int16)]))
    calls = []

    def check(a):
        calls.append(len(a) / sr)
        return "Open Spotify and" if len(calls) == 1 else "Open Spotify and play lofi."
    ep = audio.Endpointer(1.2, check=check, unfinished=audio.sounds_unfinished, background=False)
    out = audio.Recorder().record_utterance(start_timeout=5, endpointer=ep)
    assert len(out) / sr > 3.5                      # both halves, as one utterance
    assert ep.extended and len(calls) == 2
    assert ep.reuse(out) == "Open Spotify and play lofi."     # no second transcription needed


def test_recorder_stops_at_the_normal_pause_when_finished(fake_audio):
    audio, use = fake_audio
    sr = audio.SAMPLE_RATE
    use(np.concatenate([np.zeros(sr // 2, np.int16), _speech(sr, 1), np.zeros(1 * sr, np.int16),
                        _speech(sr, 1), np.zeros(5 * sr, np.int16)]))
    ep = audio.Endpointer(0.8, check=lambda a: "Open Spotify.", unfinished=audio.sounds_unfinished,
                          background=False)
    out = audio.Recorder().record_utterance(start_timeout=5, endpointer=ep)
    assert len(out) / sr < 2.0 and not ep.extended   # the second burst is a new command
    assert ep.reuse(out) == "Open Spotify."


def test_talking_again_throws_the_early_transcript_away(fake_audio):
    audio, use = fake_audio
    sr = audio.SAMPLE_RATE
    use(np.concatenate([np.zeros(sr // 2, np.int16), _speech(sr, 1), np.zeros(int(sr * 0.9), np.int16),
                        _speech(sr, 1), np.zeros(5 * sr, np.int16)]))
    seen = []
    ep = audio.Endpointer(1.2, check=lambda a: seen.append(len(a)) or f"part {len(seen)}",
                          unfinished=audio.sounds_unfinished, background=False)
    out = audio.Recorder().record_utterance(start_timeout=5, endpointer=ep)
    assert len(seen) == 2 and ep.reuse(out) == "part 2"   # the 0.9 s pause was shorter than 1.2 s
    assert len(out) / sr > 2.5


def test_a_failed_early_transcript_is_not_reused(fake_audio):
    audio, use = fake_audio
    sr = audio.SAMPLE_RATE
    use(np.concatenate([np.zeros(sr // 2, np.int16), _speech(sr, 1), np.zeros(5 * sr, np.int16)]))

    def boom(a):
        raise RuntimeError("model fell over")
    ep = audio.Endpointer(0.8, check=boom, background=False)
    out = audio.Recorder().record_utterance(start_timeout=5, endpointer=ep)
    assert out is not None and ep.reuse(out) is None


def test_stt_prompt_adds_names_once():
    from companion.voice.stt import PROMPT, stt_prompt
    assert stt_prompt([]) == PROMPT
    p = stt_prompt(["Obsidian", "obsidian", "Veritasium", ""])
    assert p == "Obsidian, Veritasium. " + PROMPT


# ---------------------------------------------------------------- GPU speech recognition
class _Seg:
    def __init__(self, text):
        self.text, self.avg_logprob, self.no_speech_prob = text, -0.05, 0.01


def test_gpu_plan_and_fallback_to_cpu(monkeypatch, tmp_path, isolated_app_data):
    from companion.settings import Settings
    from companion.voice import stt
    monkeypatch.setattr(stt, "cuda_ready", lambda: True)
    t = stt.Transcriber(Settings(), tmp_path)
    assert t.plan() == (stt.GPU_MODEL, None) and t.device == "cuda"

    loaded = []

    class Model:
        def __init__(self, name, device, **kw):
            loaded.append((name, device))
            self.device = device

        def transcribe(self, audio, **kw):
            if self.device == "cuda":
                raise RuntimeError("Library cudnn_ops64_9.dll is not found")
            return iter([_Seg("open spotify")]), None
    import faster_whisper
    monkeypatch.setattr(faster_whisper, "WhisperModel", Model)
    out = t.transcribe(np.zeros(16000, np.float32))
    assert out.text == "open spotify"
    assert loaded[0] == (stt.GPU_MODEL, "cuda") and loaded[1][1] == "cpu"
    assert t.plan()[0] != stt.GPU_MODEL and t.device == "cpu"      # stays on the CPU after that


def test_eco_mode_keeps_speech_on_the_cpu(monkeypatch, tmp_path, isolated_app_data):
    from companion.settings import Settings
    from companion.voice import stt
    monkeypatch.setattr(stt, "cuda_ready", lambda: True)
    s = Settings()
    s.update({"performance.mode": "eco"}, source="settings_ui")
    assert stt.Transcriber(s, tmp_path).plan() == stt.PLANS["eco"]


# ---------------------------------------------------------------- reply mode
@pytest.mark.parametrize("mode, voice_in, typed", [("voice", True, False), ("text", False, False), ("both", True, False)])
def test_reply_mode_decides_what_is_spoken(voice, mode, voice_in, typed):
    voice.settings.update({"voice.reply": mode}, source="test")
    assert voice.should_speak({"input_mode": "voice"}) is voice_in
    assert voice.should_speak({"input_mode": "text"}) is typed          # typing gets a text reply

